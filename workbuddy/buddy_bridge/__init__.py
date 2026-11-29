"""WorkBuddy <-> M5StickCPlus Hardware Buddy bridge.

Implements the desktop side of the claude-desktop-buddy BLE/serial wire
protocol so WorkBuddy can drive the same ESP32 desk pet that Claude Desktop
normally drives.
"""

from .bridge import BuddyBridge
from .transport import AutoTransport, BleTransport, SerialTransport, TransportError

__all__ = [
    "BuddyBridge",
    "AutoTransport",
    "BleTransport",
    "SerialTransport",
    "TransportError",
]
