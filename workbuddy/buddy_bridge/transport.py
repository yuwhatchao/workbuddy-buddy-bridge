"""Dual-channel transport for the Hardware Buddy.

BLE (Nordic UART Service) is preferred; USB serial is the fallback. Both
carry the same newline-delimited UTF-8 JSON protocol, so the bridge layer
above does not need to know which one is live.

BLE details (from REFERENCE.md):
    Service 6e400001-b5a3-f393-e0a9-e50e24dcca9e
    RX      6e400002-...  central -> stick, WRITE (we write here)
    TX      6e400003-...  stick -> central, NOTIFY (we subscribe here)
"""

from __future__ import annotations

import asyncio
import collections
import logging
import threading
import time
from abc import ABC, abstractmethod
from typing import Deque, List, Optional

log = logging.getLogger("buddy_bridge.transport")

NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"


class TransportError(RuntimeError):
    """Raised when a channel cannot be opened or written to."""


class BaseTransport(ABC):
    """Minimal line-oriented transport interface."""

    name = "base"

    @abstractmethod
    def send_line(self, line: str) -> None:
        """Send one JSON line (newline added by the implementation)."""

    @abstractmethod
    def read_lines(self, timeout: float = 0.0) -> List[str]:
        """Return lines received so far, waiting up to `timeout` seconds."""

    @abstractmethod
    def close(self) -> None:
        """Release the channel."""

    @property
    def alive(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# USB serial — the firmware reads JSON from Serial in dataPoll() and writes
# its replies with Serial.println(), so this is a plain 115200 8N1 link.
# ---------------------------------------------------------------------------
class SerialTransport(BaseTransport):
    name = "serial"

    def __init__(self, port: Optional[str] = None, baudrate: int = 115200):
        import serial  # imported lazily so a BLE-only setup still imports

        self._port = port or self.autodetect()
        self._serial = serial.Serial(self._port, baudrate, timeout=0)
        self._buf = ""
        log.info("serial connected: %s", self._port)

    @staticmethod
    def autodetect() -> str:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
        if not ports:
            raise TransportError("no USB serial port found")
        # M5StickCPlus bridges show up as CP210x / CH340 / CH9102 / FTDI.
        # Prefer those, but fall back to whatever serial port exists.
        keywords = ("cp210", "ch340", "ch910", "ftdi", "usb serial", "usb-serial")
        preferred = [
            p for p in ports
            if any(k in ((p.description or "") + " " + (p.manufacturer or "")).lower()
                   for k in keywords)
        ]
        return (preferred or ports)[0].device

    def send_line(self, line: str) -> None:
        self._serial.write((line + "\n").encode("utf-8"))
        self._serial.flush()

    def read_lines(self, timeout: float = 0.0) -> List[str]:
        deadline = time.monotonic() + max(timeout, 0.0)
        out: List[str] = []
        while True:
            n = self._serial.in_waiting
            if n:
                self._buf += self._serial.read(n).decode("utf-8", "replace")
                while "\n" in self._buf:
                    raw, self._buf = self._buf.split("\n", 1)
                    raw = raw.strip()
                    if raw:
                        out.append(raw)
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return out

    @property
    def alive(self) -> bool:
        return bool(getattr(self, "_serial", None) and self._serial.is_open)

    def close(self) -> None:
        if getattr(self, "_serial", None) and self._serial.is_open:
            self._serial.close()


# ---------------------------------------------------------------------------
# BLE — bleak runs its own asyncio loop on a background thread so the MCP
# server (and the daemon) can stay synchronous.
# ---------------------------------------------------------------------------
class BleTransport(BaseTransport):
    name = "ble"

    def __init__(
        self,
        name_prefix: str = "Claude",
        scan_timeout: float = 5.0,
        address: Optional[str] = None,
    ):
        self.name_prefix = name_prefix
        self.scan_timeout = scan_timeout
        self.address = address
        self._loop = asyncio.new_event_loop()
        self._inbox: Deque[str] = collections.deque()
        self._buf = bytearray()
        self._client = None
        self._connected = threading.Event()
        self._thread = threading.Thread(target=self._loop_worker, daemon=True)
        self._thread.start()
        self._connect()

    # -- asyncio plumbing ---------------------------------------------------
    def _loop_worker(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run(self, coro, timeout: float):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    def _on_notify(self, _sender, data: bytearray) -> None:
        self._buf.extend(data)
        while b"\n" in self._buf:
            raw, _, rest = bytes(self._buf).partition(b"\n")
            self._buf = bytearray(rest)
            raw = raw.strip()
            if raw:
                self._inbox.append(raw.decode("utf-8", "replace"))

    def _on_disconnected(self, _client) -> None:
        self._connected.clear()
        self._client = None
        log.warning("ble disconnected")

    def _connect(self) -> None:
        async def do_connect():
            from bleak import BleakClient, BleakScanner

            device = None
            if self.address:
                device = await BleakScanner.find_device_by_address(
                    self.address, timeout=self.scan_timeout
                )
            else:
                devices = await BleakScanner.discover(timeout=self.scan_timeout)
                device = next(
                    (d for d in devices if d.name and d.name.startswith(self.name_prefix)),
                    None,
                )
            if device is None:
                raise TransportError(
                    f"no BLE device found (prefix={self.name_prefix!r}, address={self.address!r})"
                )
            client = BleakClient(device, disconnected_callback=self._on_disconnected)
            await client.connect()
            await client.start_notify(NUS_TX_UUID, self._on_notify)
            self._client = client
            self._connected.set()
            log.info("ble connected: %s (%s)", device.name, device.address)

        self._run(do_connect(), timeout=self.scan_timeout + 10)

    # -- BaseTransport ------------------------------------------------------
    def send_line(self, line: str) -> None:
        payload = (line + "\n").encode("utf-8")

        async def do_write():
            if not self._client or not self._client.is_connected:
                raise TransportError("BLE client not connected")
            # 20-byte chunks stay under the default 23-byte ATT MTU, so this
            # works even before the stick negotiates a larger MTU.
            for i in range(0, len(payload), 20):
                await self._client.write_gatt_char(
                    NUS_RX_UUID, payload[i : i + 20], response=False
                )

        self._run(do_write(), timeout=10)

    def read_lines(self, timeout: float = 0.0) -> List[str]:
        deadline = time.monotonic() + max(timeout, 0.0)
        out: List[str] = []
        while True:
            while self._inbox:
                out.append(self._inbox.popleft())
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return out

    @property
    def alive(self) -> bool:
        return bool(
            self._connected.is_set()
            and self._client is not None
            and self._client.is_connected
        )

    def close(self) -> None:
        if self._client:
            try:
                self._run(self._client.disconnect(), timeout=5)
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=2)


# ---------------------------------------------------------------------------
# AutoTransport — BLE first, serial fallback, and periodic recovery.
# ---------------------------------------------------------------------------
class AutoTransport(BaseTransport):
    name = "auto"

    def __init__(
        self,
        prefer: str = "ble",
        serial_port: Optional[str] = None,
        name_prefix: str = "Claude",
        scan_timeout: float = 5.0,
        ble_address: Optional[str] = None,
        retry_interval: float = 30.0,
    ):
        if prefer not in ("ble", "serial"):
            raise ValueError("prefer must be 'ble' or 'serial'")
        self.prefer = prefer
        self.serial_port = serial_port
        self.name_prefix = name_prefix
        self.scan_timeout = scan_timeout
        self.ble_address = ble_address
        self.retry_interval = retry_interval
        self._current: Optional[BaseTransport] = None
        self._last_failed_probe = 0.0
        self._lock = threading.RLock()

    def _open(self, kind: str) -> BaseTransport:
        if kind == "ble":
            return BleTransport(self.name_prefix, self.scan_timeout, self.ble_address)
        return SerialTransport(self.serial_port)

    def _order(self):
        return ("ble", "serial") if self.prefer == "ble" else ("serial", "ble")

    def _ensure(self, force: bool = False) -> BaseTransport:
        if self._current and self._current.alive and not force:
            return self._current
        if self._current:
            try:
                self._current.close()
            except Exception:
                pass
            self._current = None
        errors = []
        for kind in self._order():
            try:
                self._current = self._open(kind)
                return self._current
            except Exception as exc:
                errors.append(f"{kind}: {exc}")
        raise TransportError("; ".join(errors))

    def _maybe_recover(self) -> None:
        """Try the preferred channel again after a cooldown, even if the
        current fallback is still alive (e.g. BLE came back after a reset)."""
        now = time.monotonic()
        if now - self._last_failed_probe < self.retry_interval:
            return
        self._last_failed_probe = now
        preferred = self._order()[0]
        if self._current and self._current.name == preferred:
            return
        try:
            candidate = self._open(preferred)
        except Exception:
            return
        if self._current:
            try:
                self._current.close()
            except Exception:
                pass
        self._current = candidate
        log.info("recovered preferred channel: %s", preferred)

    def send_line(self, line: str) -> None:
        with self._lock:
            self._maybe_recover()
            try:
                self._ensure().send_line(line)
            except Exception as exc:
                log.warning("send on %s failed (%s); forcing channel switch",
                            self._current.name if self._current else "none", exc)
                self._ensure(force=True).send_line(line)

    def read_lines(self, timeout: float = 0.0) -> List[str]:
        with self._lock:
            try:
                transport = self._ensure()
            except TransportError:
                return []
            return transport.read_lines(timeout)

    @property
    def alive(self) -> bool:
        return bool(self._current and self._current.alive)

    @property
    def channel(self) -> str:
        return self._current.name if self._current else "none"

    def close(self) -> None:
        with self._lock:
            if self._current:
                try:
                    self._current.close()
                except Exception:
                    pass
                self._current = None
