"""Storage invariants for command receipts and long-lived checkouts."""

import tempfile
import unittest
from pathlib import Path

from codex_sift.store import Store
from codex_sift.usage import stats


class LedgerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(base=Path(temp.name))

    def test_recent_run_and_corrupt_rows(self):
        self.store.ledger.write_bytes(
            b'\xff\xfe\n[1]\nnull\n{"raw":true,"sent":0}\n'
            b'{"raw":100,"sent":101}\n{"raw":15,"sent":-1}\n'
        )
        for n in range(12):
            self.store.record({"id": n, "command": "abc", "raw": 20, "sent": n})
        self.store.record(
            {"id": 12, "command": "other", "raw": 20, "sent": 20, "digest": "abc"}
        )
        with self.store.ledger.open("ab") as f:
            f.write(b'{"command":"abc"')
        self.assertEqual(self.store.latest_for_command("abc")["id"], 11)
        self.assertIsNone(self.store.latest_for_command("missing"))
        result = stats(self.store)
        self.assertEqual(result["raw"], 260)
        self.assertEqual(result["sent"], 86)
        self.assertEqual(result["checks"], 13)
        self.assertEqual(result["shortened"], 12)
        self.assertEqual([r["id"] for r in result["recent"]], list(range(12, 4, -1)))

    def test_cleanup_leaves_unrelated_files_alone(self):
        foreign = self.store.path / ".run-user-note"
        foreign.write_bytes(b"preserve")
        self.store.clean(all_logs=True, ttl=-1)
        self.assertEqual(foreign.read_bytes(), b"preserve")

    def test_repeat_lookup_is_bounded_but_totals_are_all_time(self):
        self.assertIsNone(self.store.latest_for_command("first"))
        self.store.record({"command": "first", "raw": 1, "sent": 1})
        with self.store.ledger.open("ab") as f:
            f.write(b'{"raw":2,"sent":1,"command":"second"}\n' * 8000)
        self.assertIsNone(self.store.latest_for_command("first"))
        self.assertEqual(self.store.latest_for_command("second")["sent"], 1)
        self.assertEqual(stats(self.store)["checks"], 8001)
