"""Protocol tests that run without physical hardware."""

import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from buddy_bridge.bridge import BuddyBridge, _utf8_truncate
from buddy_bridge.transport import BaseTransport


class MockTransport(BaseTransport):
    name = "mock"

    def __init__(self, replies=()):
        self.sent = []
        self._inbox = list(replies)

    def send_line(self, line):
        self.sent.append(line)

    def read_lines(self, timeout=0.0):
        out, self._inbox = self._inbox, []
        return out

    def close(self):
        pass


class BridgeTests(unittest.TestCase):
    def test_snapshot_fields(self):
        t = MockTransport()
        b = BuddyBridge(t)
        b.push(total=2, running=1, waiting=0, msg="hello", entries=["11:49 a", "11:48 b"])
        snapshots = [json.loads(line) for line in t.sent if '"total"' in line]
        self.assertTrue(snapshots)
        last = snapshots[-1]
        self.assertEqual(last["running"], 1)
        self.assertEqual(last["msg"], "hello")
        self.assertEqual(last["entries"], ["11:49 a", "11:48 b"])
        b.stop()

    def test_permission_roundtrip_and_log_filtering(self):
        replies = [
            "[ble] connected",  # firmware debug line, must be ignored
            json.dumps({"cmd": "permission", "id": "req_1", "decision": "once"}),
        ]
        t = MockTransport(replies)
        b = BuddyBridge(t)
        b.push(waiting=1, prompt={"id": "req_1", "tool": "Bash", "hint": "rm -rf x"})
        time.sleep(0.4)
        msgs = b.read_messages()
        decisions = [m for m in msgs if m.get("cmd") == "permission"]
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["decision"], "once")
        self.assertEqual(decisions[0]["id"], "req_1")
        self.assertEqual(b.read_messages(), [])
        b.stop()

    def test_clear_prompt(self):
        t = MockTransport()
        b = BuddyBridge(t)
        b.push(waiting=1, prompt={"id": "r1", "tool": "Bash", "hint": "x"})
        b.clear_prompt()
        self.assertNotIn("prompt", b.snapshot)
        self.assertEqual(b.snapshot["waiting"], 0)
        b.stop()

    def test_utf8_boundary_truncate(self):
        truncated = _utf8_truncate("你好世界" * 10, 23)
        self.assertLessEqual(len(truncated.encode("utf-8")), 23)
        truncated.encode("utf-8").decode("utf-8")  # must not raise
        self.assertEqual(_utf8_truncate("short", 23), "short")

    def test_oversized_event_skipped(self):
        t = MockTransport()
        b = BuddyBridge(t)
        result = b.send_event("assistant", [{"type": "text", "text": "x" * 5000}])
        self.assertTrue(result.startswith("skipped"))
        b.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
