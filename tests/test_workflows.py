"""End-to-end receipt recovery without an installed CLI or user configuration."""

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import build


@unittest.skipUnless(os.name == "posix", "checks POSIX shell suggestions")
class ReceiptWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        # A developer trying the checkout may have Python but no codex-sift on PATH.
        binary = self.root / "bin"
        binary.mkdir()
        (binary / "python3").symlink_to(sys.executable)
        self.env = dict(
            os.environ,
            HOME=str(self.root),
            PATH=str(binary),
            XDG_STATE_HOME=str(self.root / "state"),
            CODEX_HOME=str(self.root / "codex"),
            PYTHONDONTWRITEBYTECODE="1",
        )

    def command(self, argv, cwd, data=b""):
        return subprocess.run(
            argv,
            cwd=cwd,
            env=self.env,
            input=data,
            capture_output=True,
            check=False,
            timeout=15,
        )

    def exercise_receipt(self, launcher, cwd):
        data = b"PASS example\r\n" * 200 + b"\x1b[31merror: final\x1b[0m\xff"
        result = self.command(
            [sys.executable, launcher, "filter", "--limit", "512"], cwd, data
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual(len(result.stdout), 512)
        footer = result.stdout.decode().splitlines()[-1]
        match = re.search(r"^\[[^:]+: (.+ show [0-9a-f]{12})\b", footer)
        self.assertIsNotNone(match, footer)
        # Copy the displayed command as a user would, changing only the view mode.
        argv = shlex.split(match[1]) + ["--raw"]
        recovered = self.command(argv, cwd)
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(recovered.stdout, data)

    def test_checkout_receipt_without_path_install(self):
        self.exercise_receipt("./sift", Path(__file__).resolve().parents[1])

    def test_zipapp_receipt_with_spaces_in_path(self):
        app = build.build(self.root / "local app" / "sift")
        self.exercise_receipt(app, self.root)

    def test_demo_and_lookup_use_utf8_even_with_ascii_stdio(self):
        app = build.build(self.root / "sift")
        self.env["PYTHONIOENCODING"] = "ascii"
        demo = self.command([app, "demo"], self.root)
        self.assertEqual(demo.returncode, 0, demo.stderr)
        demo.stdout.decode("utf-8")
        data = ("PASS fast\n" * 500 + "error: missing 文件\n").encode()
        filtered = self.command([app, "filter"], self.root, data)
        self.assertEqual(filtered.returncode, 0, filtered.stderr)
        key = re.search(r"show ([0-9a-f]{12})", filtered.stdout.decode())[1]
        lookup = self.command([app, "show", key, "--find", "missing"], self.root)
        self.assertEqual(lookup.returncode, 0, lookup.stderr)
        self.assertIn("missing 文件", lookup.stdout.decode())

    def test_json_piped_bytes_and_interleaved_stderr_round_trip(self):
        app = build.build(self.root / "sift")
        data = ("hello सुन्दर\r\n" * 200).encode() + b"\xff"
        # Write through the actual child file descriptors, without buffering.
        child = (
            "import os,sys; "
            "os.write(1,sys.stdin.buffer.read()); "
            "os.write(2,b'error: stderr\\r\\n'); "
            "os.write(1,b'last stdout\\x00'); "
            "sys.exit(7)"
        )
        expected = data + b"error: stderr\r\nlast stdout\x00"
        result = self.command(
            [app, "run", "--json", "--", sys.executable, "-c", child], self.root, data
        )
        self.assertEqual(result.returncode, 7, result.stderr)
        row = json.loads(result.stdout)
        self.assertEqual(row["exit"], result.returncode)
        self.assertTrue(row["partial"])
        self.assertEqual(row["raw_bytes"], len(expected))
        self.assertIn("error: stderr", row["preview"])
        raw = self.command([app, "show", row["id"], "--raw"], self.root)
        self.assertEqual(raw.returncode, 0, raw.stderr)
        self.assertEqual(raw.stdout, expected)

    def test_no_store_does_not_require_a_writable_state_directory(self):
        app = build.build(self.root / "sift")
        blocked = self.root / "not-a-directory"
        blocked.write_bytes(b"unchanged")
        self.env["XDG_STATE_HOME"] = str(blocked)
        data = b"ok 12 library\r\n" * 700
        result = self.command([app, "filter", "--no-store", "--json"], self.root, data)
        self.assertEqual(result.returncode, 0, result.stderr)
        row = json.loads(result.stdout)
        self.assertTrue(row["partial"])
        self.assertIsNone(row["id"])
        self.assertIsNone(row["exit"])
        self.assertEqual(blocked.read_bytes(), b"unchanged")
        self.assertFalse((self.root / ".local").exists())

    def test_closed_pipe_does_not_leave_a_shutdown_traceback(self):
        app = build.build(self.root / "sift")
        filtered = self.command([app, "filter", "--json"], self.root, b"x" * 2500)
        self.assertEqual(filtered.returncode, 0, filtered.stderr)
        key = json.loads(filtered.stdout)["id"]
        # Emulate a downstream consumer such as head finishing before show.
        reader, writer = os.pipe()
        os.close(reader)
        try:
            result = subprocess.run(
                [app, "show", key, "--raw"],
                cwd=self.root,
                env=self.env,
                stdout=writer,
                stderr=subprocess.PIPE,
                check=False,
                timeout=15,
            )
        finally:
            os.close(writer)
        self.assertNotEqual(result.returncode, 120, result.stderr)
        self.assertNotIn(b"BrokenPipeError", result.stderr)
