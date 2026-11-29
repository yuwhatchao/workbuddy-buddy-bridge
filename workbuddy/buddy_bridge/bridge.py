"""Bridge logic: keep the stick fed with snapshots and collect its replies.

The firmware treats a snapshot older than ~30 s as "no desktop connected",
so a background thread sends a keepalive every 10 s (matching what the
Claude desktop apps do). All state changes are merged into one current
snapshot; a change pushes it immediately.
"""

from __future__ import annotations

import collections
import json
import logging
import threading
import time
from typing import Any, Deque, Dict, List, Optional

from .transport import AutoTransport, BaseTransport, TransportError

log = logging.getLogger("buddy_bridge.bridge")

MAX_MSG_BYTES = 23          # firmware msg[24]
MAX_LINE_BYTES = 91         # firmware lines[8][92]
MAX_ENTRY_BYTES = 91
MAX_EVENT_BYTES = 4000      # firmware drops turn events > 4KB


def _utf8_truncate(text: str, max_bytes: int) -> str:
    """Truncate on a UTF-8 character boundary so the C strncpy never cuts
    a multibyte sequence in half (which would render as mojibake)."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    raw = raw[:max_bytes]
    while raw:
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raw = raw[:-1]
    return ""


class BuddyBridge:
    """Desktop-side adapter speaking the Hardware Buddy wire protocol."""

    def __init__(self, transport: Optional[BaseTransport] = None):
        self.transport = transport if transport is not None else AutoTransport()
        self.snapshot: Dict[str, Any] = {
            "total": 0,
            "running": 0,
            "waiting": 0,
            "msg": "WorkBuddy connected",
            "entries": [],
            "tokens": 0,
            "tokens_today": 0,
        }
        self._inbox: Deque[Dict[str, Any]] = collections.deque()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._heartbeat = 10.0
        self.last_status: Optional[Dict[str, Any]] = None
        self.last_error: Optional[str] = None
        self.sent_count = 0
        self.received_count = 0

    # -- lifecycle ----------------------------------------------------------
    def start(self, heartbeat: float = 10.0, sync_time: bool = True) -> None:
        """Start the background keepalive/receive loop (idempotent)."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._heartbeat = heartbeat
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._worker, args=(sync_time,), daemon=True,
                name="buddy-heartbeat",
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)
        self._thread = None
        self.transport.close()

    def _worker(self, sync_time: bool) -> None:
        if sync_time:
            try:
                self.send_time()
            except Exception as exc:
                self.last_error = f"time sync: {exc}"
                log.warning("time sync failed: %s", exc)
        # Push the current snapshot immediately on connect.
        try:
            self._send_snapshot()
        except Exception as exc:
            self.last_error = f"initial snapshot: {exc}"
            log.warning("initial snapshot failed: %s", exc)

        next_hb = time.monotonic() + self._heartbeat
        while not self._stop.wait(0.2):
            try:
                for line in self.transport.read_lines(0.05):
                    self._handle_line(line)
            except Exception as exc:
                self.last_error = f"receive: {exc}"
            if time.monotonic() >= next_hb:
                try:
                    self._send_snapshot()
                except Exception as exc:
                    self.last_error = f"heartbeat: {exc}"
                    log.warning("heartbeat failed: %s", exc)
                next_hb = time.monotonic() + self._heartbeat

    # -- protocol primitives ------------------------------------------------
    def _send(self, obj: Dict[str, Any]) -> None:
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        self.transport.send_line(line)
        self.sent_count += 1

    def _send_snapshot(self) -> None:
        with self._lock:
            snap = dict(self.snapshot)
        # Clamp to the firmware's fixed-size C buffers.
        snap["msg"] = _utf8_truncate(str(snap.get("msg", "")), MAX_MSG_BYTES)
        entries = snap.get("entries") or []
        snap["entries"] = [_utf8_truncate(str(e), MAX_ENTRY_BYTES) for e in entries[:8]]
        self._send(snap)

    def _handle_line(self, line: str) -> None:
        line = line.strip()
        if not line.startswith("{"):
            log.debug("device log: %s", line)
            return  # firmware prints [ble] ..., shake: ..., etc.
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(obj, dict):
            return
        self.received_count += 1
        if obj.get("ack") == "status":
            self.last_status = obj
        # Permission decisions and any other device-originated commands go
        # to the inbox for the caller to inspect.
        with self._lock:
            self._inbox.append(obj)
            while len(self._inbox) > 200:
                self._inbox.popleft()
        log.info("device -> host: %s", line)

    # -- public API ---------------------------------------------------------
    def connect(self) -> str:
        """Force channel setup and return the active channel name."""
        from .transport import TransportError as _TE

        with self._lock:
            try:
                self.transport._ensure()
            except _TE as exc:
                self.last_error = str(exc)
                return f"error: {exc}"
        self.start()
        return self.channel

    @property
    def channel(self) -> str:
        return getattr(self.transport, "channel", self.transport.name)

    @property
    def alive(self) -> bool:
        return self.transport.alive

    def push(self, **fields: Any) -> str:
        """Merge fields into the snapshot and push it immediately.

        Example fields: total=1, running=1, waiting=0, msg='thinking...',
        entries=['10:42 reading file'], tokens=184502,
        tokens_today=31200, prompt={'id':'req_1','tool':'Bash','hint':'rm -rf x'}.
        Pass prompt=None (or omit it) to clear a pending approval.
        """
        self.start()
        with self._lock:
            for key, value in fields.items():
                if value is None:
                    self.snapshot.pop(key, None)
                else:
                    self.snapshot[key] = value
        try:
            self._send_snapshot()
            self.last_error = None
            return f"ok via {self.channel}"
        except Exception as exc:
            self.last_error = str(exc)
            return f"error: {exc}"

    def clear_prompt(self) -> str:
        """Dismiss the approval panel on the stick after it was answered."""
        return self.push(prompt=None, waiting=0)

    def send_event(self, role: str, content: Any) -> str:
        """Send a one-shot turn event (assistant text, tool call, etc.)."""
        self.start()
        obj = {"evt": "turn", "role": role, "content": content}
        try:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            if len(raw) > MAX_EVENT_BYTES:
                return f"skipped: event is {len(raw)} bytes (limit {MAX_EVENT_BYTES})"
            self._send(obj)
            self.last_error = None
            return f"ok via {self.channel}"
        except Exception as exc:
            self.last_error = str(exc)
            return f"error: {exc}"

    def send_time(self) -> str:
        """Sync the stick's RTC: [epoch seconds, local UTC offset seconds]."""
        if time.daylight and time.localtime().tm_isdst:
            tz_offset = -time.altzone
        else:
            tz_offset = -time.timezone
        try:
            self._send({"time": [int(time.time()), int(tz_offset)]})
            return "ok"
        except Exception as exc:
            self.last_error = str(exc)
            return f"error: {exc}"

    def send_command(self, cmd: str, **payload: Any) -> str:
        """Send a command with a `cmd` field (owner, name, unpair, status...).

        The firmware acks every command; read the ack with read_messages().
        """
        self.start()
        obj = {"cmd": cmd}
        obj.update(payload)
        try:
            self._send(obj)
            return f"sent {cmd} via {self.channel}"
        except Exception as exc:
            self.last_error = str(exc)
            return f"error: {exc}"

    def read_messages(self, limit: int = 50, clear: bool = True) -> List[Dict[str, Any]]:
        """Drain device-originated messages (permission decisions, acks)."""
        with self._lock:
            items = list(self._inbox)[:limit]
            if clear:
                for _ in range(min(limit, len(self._inbox))):
                    self._inbox.popleft()
        return items

    def info(self) -> Dict[str, Any]:
        with self._lock:
            snap = dict(self.snapshot)
        return {
            "channel": self.channel,
            "alive": self.alive,
            "heartbeat_s": self._heartbeat,
            "sent": self.sent_count,
            "received": self.received_count,
            "last_error": self.last_error,
            "snapshot": snap,
            "last_status": self.last_status,
            "pending_messages": len(self._inbox),
        }
