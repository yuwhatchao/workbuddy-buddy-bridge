#!/usr/bin/env python3
"""Standalone daemon: watch a JSON state file and forward it to the stick.

Usage:
    python -m buddy_bridge.daemon \
        --state  C:/path/state.json \
        --messages C:/path/messages.jsonl \
        --prefer ble

Write a snapshot to the state file (any JSON object with the protocol
fields). The daemon pushes it immediately, then keeps a 10 s heartbeat so
the stick never falls asleep. Device-originated messages (permission
decisions, acks) are appended to the messages file as JSON lines.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

from .bridge import BuddyBridge
from .transport import AutoTransport

log = logging.getLogger("buddy_bridge.daemon")


def _read_state(path: Path) -> Dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("cannot read state file %s: %s", path, exc)
        return {}


def _default_runtime_dir() -> Path:
    """Writable runtime dir next to the exe (or next to the source in dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    here = _default_runtime_dir()
    parser.add_argument("--state", type=Path, default=here / "state.json")
    parser.add_argument("--messages", type=Path, default=here / "messages.jsonl")
    parser.add_argument("--prefer", choices=("ble", "serial"), default="ble")
    parser.add_argument("--port", default=None, help="force a serial port, e.g. COM3")
    parser.add_argument("--address", default=None, help="force a BLE MAC address")
    parser.add_argument("--heartbeat", type=float, default=10.0)
    parser.add_argument("--poll", type=float, default=0.5)
    parser.add_argument("--once", action="store_true", help="push once and exit")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    bridge = BuddyBridge(
        AutoTransport(
            prefer=args.prefer,
            serial_port=args.port,
            ble_address=args.address,
        )
    )
    log.info("connecting (prefer=%s, state=%s)", args.prefer, args.state)
    result = bridge.connect()
    log.info("connected via %s", result)
    bridge.send_time()
    bridge.push(**_read_state(args.state))
    log.info("initial snapshot pushed")

    if args.once:
        for msg in bridge.read_messages(clear=True):
            log.info("device: %s", msg)
        bridge.stop()
        return 0

    last_mtime = args.state.stat().st_mtime if args.state.exists() else 0.0
    last_push = time.monotonic()
    try:
        while True:
            try:
                mtime = args.state.stat().st_mtime if args.state.exists() else 0.0
            except OSError:
                mtime = 0.0
            if mtime != last_mtime:
                last_mtime = mtime
                state = _read_state(args.state)
                if state:
                    log.info("state changed -> pushing")
                    bridge.push(**state)
                    last_push = time.monotonic()

            if time.monotonic() - last_push >= args.heartbeat:
                bridge.push()  # heartbeat: re-send unchanged snapshot
                last_push = time.monotonic()

            messages = bridge.read_messages(clear=True)
            if messages:
                with args.messages.open("a", encoding="utf-8") as fh:
                    for msg in messages:
                        fh.write(json.dumps(msg, ensure_ascii=False) + "\n")
                log.info("wrote %d device message(s)", len(messages))

            time.sleep(args.poll)
    except KeyboardInterrupt:
        log.info("stopping")
    finally:
        bridge.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
