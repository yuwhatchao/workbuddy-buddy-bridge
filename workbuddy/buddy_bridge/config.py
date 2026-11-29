"""Manage the WorkBuddy MCP configuration file safely.

Only touches the `buddy-bridge` entry; all other MCP servers in the file are
preserved. Writes atomically so a crash never leaves a half-written config.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Tuple

SERVER_KEY = "buddy-bridge"


def mcp_config_path() -> Path:
    """~/.workbuddy/mcp.json, cross-platform."""
    return Path(os.path.expanduser("~")) / ".workbuddy" / "mcp.json"


def self_command() -> Tuple[str, list]:
    """Return (command, args) that re-launches this program in MCP mode.

    In a frozen (PyInstaller) build sys.executable is the .exe itself.
    In development it's the Python interpreter, so we pass the entry script.
    """
    if getattr(sys, "frozen", False):
        return sys.executable, ["--mcp"]
    entry = Path(__file__).resolve().parent.parent / "entry.py"
    return sys.executable, [str(entry), "--mcp"]


def read_config(path: Path | None = None) -> Dict[str, Any]:
    path = path or mcp_config_path()
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def desired_entry() -> Dict[str, Any]:
    command, args = self_command()
    return {"command": command, "args": args}


def is_configured(path: Path | None = None) -> bool:
    path = path or mcp_config_path()
    cfg = read_config(path)
    servers = cfg.get("mcpServers", {})
    return isinstance(servers, dict) and SERVER_KEY in servers


def configure(path: Path | None = None, make_backup: bool = True) -> Dict[str, Any]:
    """Install/update the buddy-bridge MCP entry. Returns the resulting config."""
    path = path or mcp_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists() and make_backup:
        backup = path.with_suffix(".json.bak")
        try:
            shutil.copy2(path, backup)
        except OSError:
            pass

    cfg = read_config(path)
    servers = cfg.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    servers[SERVER_KEY] = desired_entry()
    cfg["mcpServers"] = servers

    # Atomic write: temp file in the same dir, then replace.
    fd, tmp_name = tempfile.mkstemp(prefix="mcp-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return cfg


def unconfigure(path: Path | None = None) -> bool:
    path = path or mcp_config_path()
    cfg = read_config(path)
    servers = cfg.get("mcpServers")
    if not isinstance(servers, dict) or SERVER_KEY not in servers:
        return False
    del servers[SERVER_KEY]
    cfg["mcpServers"] = servers
    fd, tmp_name = tempfile.mkstemp(prefix="mcp-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return True


def config_summary(path: Path | None = None) -> str:
    path = path or mcp_config_path()
    cfg = read_config(path)
    servers = cfg.get("mcpServers", {})
    names = list(servers) if isinstance(servers, dict) else []
    entry = servers.get(SERVER_KEY) if isinstance(servers, dict) else None
    lines = [f"配置文件：{path}", f"文件状态：{'存在' if path.exists() else '不存在'}",
             f"已配置的 MCP server：{', '.join(names) if names else '（无）'}"]
    if entry:
        lines.append(f"buddy-bridge 命令：{entry.get('command')} {' '.join(entry.get('args', []))}")
    return "\n".join(lines)
