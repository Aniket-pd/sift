"""Exercise interrupted captures in isolated projects using only synthetic logs."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = [sys.executable, str(Path(__file__).resolve().parents[1] / "sift")]
LINE = b"synthetic interrupted output\n"
PAYLOAD = LINE * 700
# A socket on stdin lets the worker signal that its log is already on disk,
# then pause while another Sift invocation cleans the checkout.
WORKER = f"""
import os
os.write(1, {LINE!r} * 700)
os.write(0, b"R")
os.read(0, 1)
"""


@unittest.skipUnless(os.name == "posix", "requires POSIX descriptors and signals")
class InterruptedCaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / ".git").mkdir()
        self.state = self.root / "state"
        env = dict(
            os.environ,
            HOME=str(self.root),
            XDG_STATE_HOME=str(self.state),
            CODEX_HOME=str(self.root / "codex"),
            PYTHONDONTWRITEBYTECODE="1",
        )
        self.options = {
            "cwd": self.root,
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }

    def invoke(self, *args, data=b""):
        result = subprocess.run(
            CLI + list(args), input=data, timeout=15, check=False, **self.options
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def start_capture(self):
        self.control, worker = socket.socketpair()
        self.control.settimeout(15)
        self.addCleanup(self.control.close)
        with worker:
            self.capture = subprocess.Popen(
                CLI + ["run", "--json", "--", sys.executable, "-c", WORKER],
                stdin=worker,
                **self.options,
            )
        self.addCleanup(self.stop_capture)
        self.assertEqual(self.control.recv(1), b"R")

    def stop_capture(self):
        self.control.close()
        if self.capture.poll() is None:
            self.capture.kill()
        self.capture.communicate(timeout=15)

    def interrupt(self):
        self.start_capture()
        self.capture.terminate()
        self.capture.wait(timeout=15)
        self.control.shutdown(socket.SHUT_WR)
        self.assertEqual(self.control.recv(1), b"")

    def assert_no_raw_output(self):
        for path in self.state.rglob("*"):
            if path.is_file():
                self.assertNotIn(LINE, path.read_bytes(), path.name)

    def test_clean_during_active_capture_preserves_recovery(self):
        self.start_capture()
        self.invoke("clean")
        self.control.sendall(b"X")
        out, err = self.capture.communicate(timeout=15)
        self.assertEqual(self.capture.returncode, 0, err)
        key = json.loads(out)["id"]
        self.assertEqual(self.invoke("show", key, "--raw"), PAYLOAD)

    def test_clean_discards_interrupted_output(self):
        self.interrupt()
        self.invoke("clean")
        self.assert_no_raw_output()

    def test_only_expired_legacy_capture_is_pruned(self):
        self.invoke("filter", data=b"quiet\n")
        legacy = next(self.state.rglob("runs.jsonl")).parent / ".run-abcdefgh"
        legacy.write_bytes(PAYLOAD)
        self.invoke("clean")
        self.assertTrue(legacy.is_file())
        os.utime(legacy, (1, 1))
        self.invoke("filter", data=b"quiet\n")
        self.assertFalse(legacy.exists())
