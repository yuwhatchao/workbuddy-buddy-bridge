#!/usr/bin/env python3
"""Single entry point for the WorkBuddy Buddy Bridge executable.

Modes:
    (no args)   open the one-click GUI launcher
    --mcp       run as an MCP stdio server (invoked by WorkBuddy)
    --daemon    run the standalone state-file daemon
    --selftest  print a one-line health report and exit
    --version   print version and exit

Run from source:  python entry.py [mode]
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the sibling package importable when run as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from buddy_bridge import config  # noqa: E402

VERSION = "1.0.0"


def _selftest() -> int:
    print(f"version={VERSION}")
    print(f"python={sys.version.split()[0]}")
    for name in ("serial", "bleak", "mcp"):
        try:
            __import__(name)
            print(f"{name}=ok")
        except Exception as exc:
            print(f"{name}=MISSING ({exc})")
    try:
        __import__("buddy_bridge.launcher")
        print("launcher=ok")
    except Exception as exc:
        print(f"launcher=ERROR ({exc})")
    print(f"configured={config.is_configured()}")
    print(f"config_path={config.mcp_config_path()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if "--version" in args:
        print(VERSION)
        return 0
    if "--selftest" in args:
        return _selftest()
    if "--configure" in args:
        cfg = config.configure()
        cmd, extra = config.desired_entry()
        print(f"configured: {config.mcp_config_path()}")
        print(f"command: {cmd} {' '.join(str(a) for a in extra)}")
        print(f"servers: {', '.join(cfg.get('mcpServers', {}))}")
        return 0
    if "--mcp" in args:
        from buddy_bridge.mcp_server import mcp
        mcp.run(transport="stdio")
        return 0
    if "--daemon" in args:
        from buddy_bridge.daemon import main as daemon_main
        rest = [a for a in args if a != "--daemon"]
        return daemon_main(rest)

    # Default: GUI launcher. Never fail silently — show a MessageBox on error.
    try:
        # Double-clicking the exe opens a console window too; hide it in GUI mode.
        # MCP/daemon modes keep their console and are unaffected.
        try:
            import ctypes
            ctypes.windll.kernel32.FreeConsole()
        except Exception:
            pass
        from buddy_bridge.launcher import main as launcher_main
        launcher_main()
    except Exception as exc:
        import traceback
        detail = traceback.format_exc()
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None, f"启动失败：{exc}\n\n{detail[-800:]}",
                "WorkBuddy 桌宠桥接 · 启动错误", 0x00000010,
            )
        except Exception:
            print(detail, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
