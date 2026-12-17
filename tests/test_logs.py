import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from codex_sift.logs import capture, show
from codex_sift.store import Store
from codex_sift.usage import stats


class LogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        (self.repo / ".git").mkdir()
        self.store = Store(self.repo, self.base / "state")

    def preview(self, payload, limit=1200):
        out = io.BytesIO()
        rc = capture(self.store, [], limit, stdin=io.BytesIO(payload), stdout=out)
        self.assertEqual(rc, 0)
        self.assertLessEqual(len(out.getvalue()), limit)
        return out.getvalue(), list(self.store.rows())[-1]

    def test_short_input_is_byte_identical_and_not_saved(self):
        for data in (b"", b"no newline", b"\xff\x00", "✓\n".encode()):
            with self.subTest(data=data):
                out, row = self.preview(data)
                self.assertEqual(out, data)
                self.assertFalse(self.store.raw(row["id"]).exists())

    def test_json_byte_counts_precede_text_replacement(self):
        for data in (b"", b"\x00\xff\n", "😄\n".encode()):
            with self.subTest(data=data):
                out = io.BytesIO()
                self.assertEqual(
                    capture(self.store, [], 512, io.BytesIO(data), out, as_json=True), 0
                )
                self.assertEqual(len(out.getvalue().splitlines()), 1)
                self.assertEqual(
                    json.loads(out.getvalue()),
                    {
                        "exit": None,
                        "preview": data.decode("utf-8", "replace"),
                        "partial": False,
                        "id": None,
                        "raw_bytes": len(data),
                        "preview_bytes": len(data),
                    },
                )

    def test_no_store_skips_existing_store_and_never_offers_a_receipt(self):
        payload = b"ok 4 - lorem\n" * 300 + b"FAIL: cache\n"
        out = io.BytesIO()
        self.assertEqual(
            capture(
                self.store,
                [],
                512,
                io.BytesIO(payload),
                out,
                no_store=True,
                as_json=True,
            ),
            0,
        )
        view = json.loads(out.getvalue())
        self.assertTrue(view["partial"])
        self.assertIsNone(view["id"])
        self.assertIn("no log saved", view["preview"])
        self.assertIn("FAIL: cache", view["preview"])
        self.assertNotIn(" show ", view["preview"])
        self.assertEqual(list(self.store.path.iterdir()), [])

    def test_long_receipt_command_preserves_header_and_budget(self):
        data = b"ok worker\n" * 200 + b"TypeError: retry\n"
        for command in ("测" * 40, "a" * 121):
            with (
                self.subTest(command=command),
                patch("codex_sift.logs.executable", return_value=command),
            ):
                out, row = self.preview(data, 512)
                heading, *body, footer = out.decode().splitlines()
                self.assertIn(f"partial · {len(body)}/201 lines", heading)
                self.assertIn("TypeError: retry", out.decode())
                self.assertIn(f"show {row['id']}", footer)
                self.assertIn("--raw", footer)
                self.assertIn(
                    command if len(command.encode()) <= 120 else "use this CLI:", footer
                )

    def test_single_line_and_single_pass_descriptions(self):
        out, _ = self.preview(b"x" * 2048, 512)
        self.assertIn(b"1 line cropped", out)
        out, _ = self.preview(b"ok 1 - check\n" + b"x" * 2048, 512)
        self.assertIn(b"1 pass line", out)
        self.assertNotIn(b"1 pass lines", out)

    def test_mixed_passing_runners_and_errors_quoting_a_pass(self):
        passing = (
            b"test_ok (tests.TestOne.test_ok) ... ok\n"
            b"tests/payments.py::test_status PASSED [ 17%]\n"
            b"--- PASS: TestRun (0.00s)\n"
        )
        data = (
            passing * 1000
            + b"ERROR: tests/payments.py::test_status PASSED\n"
            + b"test_one (suite) ... TypeError: hidden ... ok\n"
            + passing * 1000
            + b"2 failed, 6000 passed in 2.5s\n"
        )
        out, _ = self.preview(data, 512)
        self.assertIn(b"6000 pass lines", out)
        self.assertIn(b"ERROR: tests/payments", out)
        self.assertIn(b"TypeError: hidden", out)
        self.assertIn(b"2 failed, 6000 passed", out)

    def test_numbered_log_noise_cannot_evict_a_distinct_error(self):
        noise = b"".join(
            b"logger.py:%d: error: service unavailable\n" % i for i in range(900)
        )
        error = b"src/app.c:152:1: error: undefined reference to main\n"
        for size in (512, 2400):
            with self.subTest(size=size):
                out, _ = self.preview(noise + error + noise, size)
                self.assertIn(b"undefined reference to main", out)
                self.assertIn(b"service unavailable", out)

    def test_many_failures_keep_distinct_evidence_and_actual_totals(self):
        diagnostics = "".join(
            f"FAIL: test_{i} (app.TestInvoices.test_{i})\n"
            "Traceback (most recent call last):\n"
            f'  File "test_invoice.py", line {i}, in test_{i}\n'
            f"AssertionError: {i} != {i + 1}\n"
            for i in range(30)
        )
        payload = (
            diagnostics + "Ran 30 tests in 0.1s\nFAILED (failures=30)\n"
        ).encode()
        out, _ = self.preview(payload, 2400)
        for i in range(30):
            self.assertIn(f"AssertionError: {i} != {i + 1}".encode(), out)
        small, row = self.preview(payload, 512)
        self.assertIn(b"partial", small)
        self.assertIn(b"FAIL: test_0 ", small)
        self.assertIn(b"FAIL: test_29 ", small)
        self.assertIn(b"FAILED (failures=30)", small)
        self.assertIn(b"Ran 30 tests", small)
        self.assertEqual(self.store.raw(row["id"]).read_bytes(), payload)

    def test_real_child_exit_stderr_and_argv(self):
        out = io.BytesIO()
        code = (
            "import sys; print('success\\n'*900); "
            "print(sys.argv[1],file=sys.stderr); sys.exit(7)"
        )
        arg = "ValueError: $(echo should-not-evaluate) && false"
        status = capture(self.store, [sys.executable, "-c", code, arg], 768, stdout=out)
        self.assertEqual(status, 7)
        self.assertIn(arg, out.getvalue().decode())
        self.assertIn(b"exit 7", out.getvalue())
        self.assertNotIn("should-not-evaluate", self.store.ledger.read_text())

    def test_diagnostics_before_noise(self):
        errors = [
            "\x1b[31merror TS2304: Cannot find name settings\x1b[0m",
            "    src/main.rs:12:3: error: use after move",
            "TypeError: cannot convert NaN",
            "FAIL: case charge twice",
            "panic: no clients",
            "Test Case '-[T t]' failed (0.3 seconds)",
        ]
        for error in errors:
            data = ("PASS ignored\n" * 150 + error + "\n" + "done\n" * 500).encode()
            out, item = self.preview(data, 512)
            self.assertNotIn(b"\x1b", out)
            self.assertIn(
                error.replace("\x1b[31m", "").replace("\x1b[0m", ""), out.decode()
            )
            self.assertEqual(self.store.raw(item["id"]).read_bytes(), data)

    def test_pass_summary_below_limit(self):
        data = (
            "".join("test_" + str(i) + " (suite) ... ok\n" for i in range(45))
            + "Ran 45 tests in 1.2s\n\nOK\n"
        ).encode()
        out, _ = self.preview(data, 2400)
        self.assertIn(b"45 pass lines", out)
        self.assertIn(b"Ran 45 tests", out)
        self.assertLess(len(out), len(data) // 3)

    def test_pytest_capture_flood_preserves_failure_and_totals(self):
        data = (
            "===== FAILURES =====\n____ test_first ____\nE   assert 1 == 2\n"
            "------- Captured log call -------\n"
            + "".join(f"ERROR noise.py:{i} unreadable\n" for i in range(3000))
            + "===== short test summary info =====\n"
            "FAILED tests/test_one.py::test_first - assert 1 == 2\n"
            "FAILED tests/test_two.py::test_last - assert 2 == 3\n"
            "\x1b[31m2 failed, 999 passed in 1.20s\x1b[0m\n"
        ).encode()
        out, row = self.preview(data, 512)
        for value in (
            b"E   assert 1 == 2",
            b"::test_first",
            b"::test_last",
            b"2 failed, 999 passed",
        ):
            self.assertIn(value, out)
        self.assertEqual(self.store.raw(row["id"]).read_bytes(), data)

    def test_named_failures_survive_large_error_sequences(self):
        for name, total in (
            ("--- FAIL: TestFormat", "FAIL\tpkg\t0.111s"),
            ("FAIL ui.test.ts", "Tests: 1 failed, 40 passed, 41 total"),
            ("not ok 3 - colours", "# fail 1"),
            ("test title ... FAILED", "test result: FAILED. 1 passed; 1 failed"),
            ("Test Case 'Title' failed (0.1s)", "Executed 3 tests, with 1 failure"),
        ):
            data = "".join(f"error: file.py:{i} noisy\n" for i in range(500))
            out, _ = self.preview((data + name + "\n" + total + "\n").encode(), 512)
            self.assertIn(name.encode(), out)
            self.assertIn(total.encode(), out)

    def test_long_lines_unicode_and_bounded_size(self):
        for size in (512, 768, 1640):
            data = (
                "π" * 24000 + " error: do not hide me " + "終" * 24000 + "\n"
            ).encode()
            out, item = self.preview(data, size)
            self.assertIn("do not hide me", out.decode())
            self.assertEqual(self.store.raw(item["id"]).read_bytes(), data)
            out, _ = self.preview(b"x" * 1024 * 1024, size)
            self.assertIn(b"sift", out)
            out, _ = self.preview(("测试错误\n" * 1000).encode(), size)
            out.decode("utf8")

    def test_receipt_can_show_and_find(self):
        data = "".join(f"PASS test {i}\n" for i in range(300))
        out, item = self.preview(data.encode())
        key = item["id"]
        self.assertIn(key, out.decode())
        self.assertNotIn(b"test 201\n", out)
        for span, find in (("202:203", None), (None, "Test 201")):
            result = io.StringIO()
            with redirect_stdout(result):
                show(self.store, key, span, find, False, 512)
            self.assertIn("202│ PASS test 201", result.getvalue())
        with self.assertRaises(ValueError):
            show(self.store, key, "6:1", None, False, 512)
        with self.assertRaises(ValueError):
            self.store.raw("../../etc/passwd")
        self.assertEqual(stats(self.store)["avoided"], len(data.encode()) - len(out))

    def test_search_context_merges_windows_and_marks_only_matches(self):
        data = b"first HIT\nbefore\nhit again\nHIT\nafter\n" + b".\n" * 999 + b"Hit\n"
        _, row = self.preview(data, 512)
        result = io.StringIO()
        with redirect_stdout(result):
            show(self.store, row["id"], None, "hit", False, 512, context=1)
        self.assertEqual(
            result.getvalue().splitlines(),
            [
                "> 1│ first HIT",
                "  2│ before",
                "> 3│ hit again",
                "> 4│ HIT",
                "  5│ after",
                "  1004│ .",
                "> 1005│ Hit",
            ],
        )

    def test_context_preserves_first_match_under_tight_budget(self):
        wide = "π" * 5000 + "\n"
        data = wide * 20 + "ß" * 400 + "NEEDLE" + "界" * 300 + "\n" + wide * 20
        _, row = self.preview(data.encode(), 512)
        for count in (1, 2, 20):
            result = io.StringIO()
            with self.subTest(count=count), redirect_stdout(result):
                show(self.store, row["id"], None, "needle", False, 512, context=count)
                text = result.getvalue()
                self.assertIn("> 21│", text)
                self.assertIn("NEEDLE", text)
                self.assertIn("  20│", text)
                self.assertIn("  22│", text)
                self.assertLessEqual(len(text.encode()), 512)

    def test_retention_is_local(self):
        _, row = self.preview(b"log\n" * 2000)
        path = self.store.raw(row["id"])
        other = self.store.path / "keep.log"
        other.write_text("leave this")
        self.assertEqual(self.store.clean(), 0)
        os.utime(path, (0, 0))
        self.assertEqual(self.store.clean(), 1)
        self.assertTrue(other.exists())
        self.assertFalse(path.exists())
        self.assertEqual(stats(self.store)["shortened"], 1)

    @unittest.skipUnless(os.name == "posix", "POSIX modes")
    def test_permissions_and_symlinks(self):
        _, row = self.preview(b"private\n" * 500)
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o700)
        for path in (self.store.raw(row["id"]), self.store.ledger):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        link = self.store.path / "aaaaaaaaaaaa.log"
        link.symlink_to(self.store.ledger)
        with self.assertRaises(ValueError):
            self.store.raw("aaaaaaaaaaaa")
        self.store.clean(all_logs=True)
        self.assertTrue(self.store.ledger.exists())

    def test_cli_no_shell_and_raw_recovery(self):
        path = Path(__file__).resolve().parents[1] / "sift"
        env = dict(os.environ, XDG_STATE_HOME=str(self.base / "state"))

        def call(*args, data=None):
            return subprocess.run(
                [sys.executable, str(path), *args],
                cwd=self.repo,
                input=data,
                capture_output=True,
                env=env,
                check=False,
            )

        data = b"\x00" * 20000 + b"original\n"
        self.assertEqual(call("filter", data=data).returncode, 0)
        store = Store(self.repo, self.base / "state" / "codex-sift")
        key = next(store.rows())["id"]
        self.assertEqual(call("show", key, "--raw").stdout, data)
        for flag in ("-C", "--context"):
            result = call("show", key, "--find", "original", flag, "2")
            self.assertEqual(result.returncode, 0)
            self.assertIn(b"> 1", result.stdout)
        for args in (
            ("--raw", "-C", "1"),
            ("--find", "a", "-C", "21"),
            ("--find", "a", "-C", "-1"),
        ):
            self.assertEqual(call("show", key, *args).returncode, 2)
        self.assertEqual(
            call("run", "--", "bad-command-that-is-not-here-918273").returncode, 127
        )
        self.assertEqual(
            call("run", "--", sys.executable, "-c", "exit(42)").returncode, 42
        )
        self.assertEqual(call("show", "/tmp/example").returncode, 2)
        self.assertEqual(call("clean").returncode, 0)
        self.assertEqual(call("show", key, "--raw").returncode, 2)

    def test_duplicate_without_saving_command(self):
        argv = [sys.executable, "-c", "print('ok test example\\n'*200)"]
        messages = []
        for _ in range(2):
            out = io.BytesIO()
            self.assertEqual(capture(self.store, argv, 570, stdout=out), 0)
            messages.append(out.getvalue())
        self.assertNotIn(b"identical", messages[0])
        self.assertIn(b"identical", messages[1])
        self.assertEqual(stats(self.store)["checks"], 2)
