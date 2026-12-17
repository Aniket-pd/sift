"""Regression checks for the content and limits of Sift's diagnostic views."""

import io
import os
import random
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from codex_sift.logs import MAX_LINE, capture, lines, show
from codex_sift.store import Store


class DiagnosticResilienceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(base=Path(temporary.name))

    def preview(self, data, budget=512):
        output = io.BytesIO()
        status = capture(self.store, [], budget, stdin=io.BytesIO(data), stdout=output)
        self.assertEqual(status, 0)
        preview = output.getvalue()
        self.assertLessEqual(len(preview), budget)
        row = list(self.store.rows())[-1]
        self.assertEqual((row["raw"], row["sent"]), (len(data), len(preview)))
        if preview != data:
            self.assertIn(row["id"].encode(), preview)
            self.assertEqual(self.store.raw(row["id"]).read_bytes(), data)
        return preview, row["id"]

    def find(self, key, needle):
        result = io.StringIO()
        with redirect_stdout(result):
            show(self.store, key, None, needle, False, 512)
        text = result.getvalue()
        self.assertLessEqual(len(text.encode()), 512)
        return text

    def test_last_chunk_cannot_hide_a_nearby_error(self):
        # The final short read alone does not represent the tail of the line.
        for blocks in (1, 2, 5):
            with self.subTest(blocks=blocks):
                data = (
                    b"x" * (blocks * MAX_LINE - 30) + b" error: lost line " + b"x" * 30
                )
                preview, key = self.preview(data + b"\nnext line\n")
                self.assertIn(b"error: lost line", preview)
                self.assertIn("error: lost line", self.find(key, "LOST LINE"))
                self.assertIn("2│ next line", self.find(key, "next line"))

    def test_exact_chunk_at_eof_does_not_claim_a_missing_middle(self):
        data = b"a" * MAX_LINE
        self.assertEqual(list(lines(io.BytesIO(data))), [(1, data.decode())])

    def test_search_crop_uses_original_coordinates_after_case_folding(self):
        # One sharp s expands to two characters under casefold().
        data = ("ß" * 500 + " NEEDLE " + "王" * 2000).encode()
        _, key = self.preview(data)
        self.assertIn("NEEDLE", self.find(key, "needle"))

    @unittest.skipUnless(os.name == "posix", "requires POSIX process signals")
    def test_signal_status_matches_return_code_heading_and_ledger(self):
        output = io.BytesIO()
        child = (
            "import os, signal; "
            "print('still running\\n' * 300, flush=True); "
            "os.kill(os.getpid(), signal.SIGTERM)"
        )
        status = capture(self.store, [sys.executable, "-c", child], 512, stdout=output)
        self.assertEqual(status, 128 + signal.SIGTERM)
        self.assertIn(str(status).encode(), output.getvalue().splitlines()[0])
        self.assertEqual(list(self.store.rows())[-1]["status"], status)

    def test_seeded_mixed_logs_keep_budget_and_exact_bytes(self):
        rng = random.Random(719)
        fragments = (
            b"\x1b[33mwarning: example\x1b[0m\r\n",
            b"\xff\x00\n",
            "✓ प्रगति\n".encode(),
            b"\rprogress 12%",
            b"ok 4 - package\n",
            b"\n",
            b"src/module.rs:8:3: error: value moved\n",
            b"\t" * 47,
        )
        for budget in (512, 513, 700, 701, 2400, 65536):
            with self.subTest(budget=budget):
                data = b"".join(rng.choices(fragments, k=budget // 6))
                self.assertGreater(len(data), budget)
                preview, _ = self.preview(data, budget)
                preview.decode("utf-8")
                self.assertNotIn(b"\x1b", preview)
                self.assertNotIn(b"\x00", preview)

    def test_runner_specific_diagnostics_survive_unrelated_noise(self):
        progress = [f"info: checking crate {n}" for n in range(120)]
        warnings = [f"warning: overhead {n}" for n in range(80)]
        retries = [f"ERROR: retry {n}" for n in range(120)]
        cases = (
            ("shell", progress, ["sh: cmake: command not found"], "", "cmake"),
            ("npm", progress, ["npm ERR! code ENOTFOUND"], "", "ENOTFOUND"),
            (
                "jest",
                warnings,
                ["  ● add › should add", "    Expected: 2", "    Received: 3"],
                "Tests: 1 failed, 123 total",
                "add › should add",
            ),
            (
                "rust",
                retries,
                [
                    "thread 'main' panicked at src/lib.rs:17:4:",
                    "assertion left == right failed",
                ],
                "test result: FAILED. 1 passed; 1 failed.",
                "src/lib.rs:17:4",
            ),
            (
                "go",
                retries,
                [
                    "--- FAIL: TestRead (0.03s)",
                    "   parser_test.go:45: got [] expected [1]",
                ],
                "FAIL",
                "parser_test.go:45",
            ),
        )
        for runner, noise, diagnostics, summary, needle in cases:
            with self.subTest(runner=runner):
                data = "\n".join(noise + diagnostics + noise + [summary, ""]).encode()
                preview, _ = self.preview(data, 2400)
                self.assertIn(needle, preview.decode())
