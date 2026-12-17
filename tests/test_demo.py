"""Exercise first-run CLI workflows without reading the developer's own state."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cli = Path(__file__).resolve().parents[1] / "sift"
        self.env = dict(
            os.environ,
            HOME=str(self.root),
            XDG_STATE_HOME=str(self.root / "state"),
            CODEX_HOME=str(self.root / "codex"),
            TMPDIR=str(self.root),
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
        )

    def call(self, *args, data=b""):
        return subprocess.run(
            [sys.executable, str(self.cli), *args],
            cwd=self.root,
            env=self.env,
            input=data,
            capture_output=True,
            check=False,
            timeout=15,
        )

    def test_demo_finds_the_missing_line_without_project_state(self):
        result = self.call("demo", data=b"this stdin must be ignored")
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout.decode()
        self.assertNotIn("this stdin", output)
        self.assertIn("test_cart.py:28", output)
        lookup = re.search(r"show ([a-f0-9]{12}) --find coupon", output)
        self.assertIsNotNone(lookup, output)
        self.assertIn(lookup[1], output[: lookup.start()])
        self.assertNotIn("SAVE10", output[: lookup.start()])
        self.assertIn("SAVE10 expired yesterday", output[lookup.end() :])
        self.assertIn("run -- python3", output)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_arguments_gives_a_quick_start(self):
        result = self.call()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"demo", result.stdout)
        self.assertIn(b"run --", result.stdout)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_offline_hud_uses_the_panel_without_a_connection_or_project_state(self):
        target = self.root / "Sift demo.html"
        result = self.call("demo", "--hud", target.name, data=b"private input")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.iterdir()), [target])
        page = target.read_text(encoding="utf-8")
        for token in (
            'id="ring"',
            'id="usage"',
            'id="gauge"',
            'data-mode="offline"',
            'data-usage="90"',
            "function render(",
            "connect-src 'none'",
            "Sample data",
        ):
            self.assertIn(token, page)
        for token in (
            "fetch(",
            "setInterval(",
            "private input",
            str(self.root),
            "PANEL_CSS",
            "PANEL_RENDER",
            "<!-- PANEL -->",
        ):
            self.assertNotIn(token, page)

    def test_offline_hud_never_replaces_an_existing_file(self):
        original = self.root / "notes.html"
        original.write_text("keep")
        link = self.root / "link.html"
        link.symlink_to(original)
        for target in (original, link, self.root / "notes.txt"):
            with self.subTest(target=target):
                result = self.call("demo", "--hud", target.name)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn(b"Traceback", result.stderr)
                self.assertEqual(original.read_text(), "keep")
                self.assertTrue(link.is_symlink())
                self.assertFalse((self.root / "notes.txt").exists())

    def test_filter_receipt_restores_original_bytes(self):
        data = b"PASS repeated test\n" * 250 + b"Error: one remaining issue\n"
        result = self.call("filter", "--json", data=data)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = json.loads(result.stdout)
        self.assertIsNone(row["exit"])
        self.assertTrue(row["partial"])
        self.assertEqual(row["raw_bytes"], len(data))
        self.assertEqual(row["preview_bytes"], len(row["preview"].encode()))
        self.assertIn("one remaining issue", row["preview"])
        self.assertRegex(row["id"], r"^[0-9a-f]{12}$")
        self.assertEqual(self.call("show", row["id"], "--raw").stdout, data)

    def test_no_store_command_keeps_exit_and_no_state(self):
        result = self.call(
            "run",
            "--json",
            "--no-store",
            "--",
            sys.executable,
            "-c",
            "import sys; print('PASS example\\n'*300); print('FAIL case'); sys.exit(7)",
        )
        self.assertEqual(result.returncode, 7, result.stderr)
        row = json.loads(result.stdout)
        self.assertEqual(row["exit"], 7)
        self.assertTrue(row["partial"])
        self.assertIsNone(row["id"])
        self.assertIn("FAIL case", row["preview"])
        self.assertNotIn(" show ", row["preview"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_store_short_input_is_unchanged(self):
        data = b"short log\n"
        result = self.call("filter", "--no-store", data=data)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, data)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_json_launch_error_reports_the_exit(self):
        result = self.call("run", "--json", "--", "./missing-command")
        self.assertEqual(result.returncode, 127, result.stderr)
        row = json.loads(result.stdout)
        self.assertIsNone(row["id"])
        self.assertEqual(row["exit"], 127)
        self.assertFalse(row["partial"])
        self.assertEqual(row["raw_bytes"], 0)
        self.assertIn("not found", row["preview"])

    def test_invalid_examples_do_not_create_state(self):
        for args, expected in (
            (("run", "--"), b"run --"),
            (("show", "123456abcdef", "--limit", "511"), b"--limit"),
            (("show", "123456abcdef", "--limit", "65537"), b"--limit"),
            (("show", "123456abcdef", "--find", ""), b"--find"),
            (("show", "123456abcdef", "--lines", ""), b"--lines"),
        ):
            with self.subTest(args=args):
                result = self.call(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn(expected, result.stderr)
                self.assertEqual(list(self.root.iterdir()), [])
