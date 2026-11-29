#!/usr/bin/env python3
"""MCP server exposing the Hardware Buddy to WorkBuddy over stdio.

Configure in ~/.workbuddy/mcp.json:

    {
      "mcpServers": {
        "buddy-bridge": {
          "command": "python",
          "args": ["C:/Users/YuJunchao/WorkBuddy/2026-11-29-11-49-34/"
                   "claude-desktop-buddy/workbuddy/buddy_bridge/mcp_server.py"]
        }
      }
    }

Logs go to stderr only — stdout is reserved for the MCP JSON-RPC stream.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Work both as `python -m buddy_bridge.mcp_server` and as a directly
# executed script (the latter is how MCP hosts normally launch it).
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from buddy_bridge.bridge import BuddyBridge
    from buddy_bridge.transport import AutoTransport
else:
    from .bridge import BuddyBridge
    from .transport import AutoTransport

try:  # mcp 2.x renamed FastMCP -> MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

logging.basicConfig(
    level=logging.WARNING,
    stream=sys.stderr,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

mcp = FastMCP("WorkBuddy Buddy Bridge")
BRIDGE = BuddyBridge()
# Background keepalive starts at import time but never blocks MCP startup.
BRIDGE.start()


@mcp.tool()
def buddy_status(
    total: int = 0,
    running: int = 0,
    waiting: int = 0,
    msg: str = "",
    entries: Optional[List[str]] = None,
    tokens: int = 0,
    tokens_today: int = 0,
) -> str:
    """Push a session snapshot to the desk pet.

    This is the main driver: `running > 0` makes the pet busy, `waiting > 0`
    makes it impatient (LED blinks), all zero makes it sleep. `msg` is the
    one-line summary shown on the small screen; `entries` are recent
    transcript lines, newest first (up to 8).
    """
    fields: Dict[str, Any] = {
        "total": total,
        "running": running,
        "waiting": waiting,
        "tokens": tokens,
        "tokens_today": tokens_today,
    }
    if msg:
        fields["msg"] = msg
    if entries is not None:
        fields["entries"] = entries
    return BRIDGE.push(**fields)


@mcp.tool()
def buddy_message(msg: str, entries: Optional[List[str]] = None) -> str:
    """Update only the on-screen status line and transcript lines."""
    fields: Dict[str, Any] = {"msg": msg}
    if entries is not None:
        fields["entries"] = entries
    return BRIDGE.push(**fields)


@mcp.tool()
def buddy_permission(request_id: str, tool: str, hint: str = "") -> str:
    """Show an approval prompt on the stick.

    Pressing A/B on the device sends a permission decision back; collect it
    with buddy_read(). The pet will not leave the approval screen until you
    call buddy_clear_permission().
    """
    return BRIDGE.push(
        waiting=1,
        msg=f"approve: {tool}",
        prompt={"id": request_id, "tool": tool, "hint": hint},
    )


@mcp.tool()
def buddy_clear_permission() -> str:
    """Dismiss the approval panel (after the request was answered elsewhere)."""
    return BRIDGE.clear_prompt()


@mcp.tool()
def buddy_event(role: str, content: Any) -> str:
    """Send a one-shot turn event, e.g. role='assistant', content=[{'type':'text','text':'...'}].

    Events over 4 KB are dropped by the firmware to protect its 2 KB RX ring.
    """
    return BRIDGE.send_event(role, content)


@mcp.tool()
def buddy_command(cmd: str, **payload: Any) -> str:
    """Send a raw command: owner, name, unpair, status, char_begin/file/... .

    Examples:
      buddy_command('owner', name='Yu')
      buddy_command('name', name='Clawd')
      buddy_command('status')
      buddy_command('unpair')
    """
    return BRIDGE.send_command(cmd, **payload)


@mcp.tool()
def buddy_time() -> str:
    """Re-sync the stick's RTC from this machine's clock and timezone."""
    return BRIDGE.send_time()


@mcp.tool()
def buddy_read(clear: bool = True, limit: int = 50) -> str:
    """Read messages coming from the device.

    Includes `{"cmd":"permission","id":...,"decision":"once"|"deny"}` when
    someone presses A/B on the stick, and `{"ack":"status",...}` replies.
    """
    messages = BRIDGE.read_messages(limit=limit, clear=clear)
    if not messages:
        return "no messages from device"
    return json.dumps(messages, ensure_ascii=False, indent=2)


@mcp.tool()
def buddy_info() -> str:
    """Report connection channel, live state, counters and the last error."""
    return json.dumps(BRIDGE.info(), ensure_ascii=False, indent=2)


@mcp.tool()
def buddy_connect(
    prefer: str = "ble",
    port: Optional[str] = None,
    address: Optional[str] = None,
) -> str:
    """(Re)connect, optionally forcing a channel or a specific device/port.

    prefer='ble' or 'serial'. `port` is a COM port like 'COM3'; `address` is
    a BLE MAC like 'AA:BB:CC:DD:EE:FF'. Leave both empty to auto-discover.
    """
    BRIDGE.stop()
    BRIDGE.transport = AutoTransport(
        prefer=prefer,
        serial_port=port,
        ble_address=address,
    )
    return BRIDGE.connect()


if __name__ == "__main__":
    mcp.run(transport="stdio")
