import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_sift.activity import Activity
from codex_sift.activity import test_command as is_check
from codex_sift.activity import test_summary as summary
from codex_sift.live import Alerts, Monitor, advice, public_data, publish
from codex_sift.store import Store
from tests.test_context import legacy, tokens


def event(kind, **payload):
    return {"type": "event_msg", "payload": {"type": kind, **payload}}


def usage(name="one", n=900, c=600):
    return {
        "type": "token_usage_record",
        "payload": {"response_id": name, "usage": tokens(n, c)},
    }


def command(text, code=0, out=""):
    return event(
        "item_completed",
        item={
            "type": "CommandExecution",
            "command": ["zsh", "-lc", text],
            "exit_code": code,
            "aggregated_output": out,
        },
    )


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.a = Activity()
        self.a.accept(event("task_started", turn_id="t", model_context_window=1000))

    def test_task_and_thread_counters(self):
        a = self.a
        for r in (
            {"type": "turn_context", "payload": {"turn_id": "t"}},
            legacy(tokens(200, 0)),
            usage(),
            usage(),
            legacy(tokens(900, 600)),
        ):
            a.accept(r)
        m = a.metrics()
        self.assertEqual(
            [m[k] for k in ("turn", "calls", "pct", "cache", "fresh", "output")],
            [1, 1, 90, 66.7, 300, 5],
        )
        a.accept(event("task_complete"))
        self.assertFalse(a.metrics()["active"])
        a.accept(event("task_started", turn_id="next"))
        a.accept(usage("two", 100, 100))
        m = a.metrics()
        self.assertEqual(
            [m[k] for k in ("turn", "calls", "fresh", "samples", "cache")],
            [2, 1, 0, 2, 70],
        )
        for i in range(10):
            a.accept(usage(str(i), 80, 80))
        self.assertEqual(a.metrics()["cache"], 100)

    def test_legacy_totals_without_last_request(self):
        self.a.accept(legacy(None, tokens(900, 600, 40)))
        self.a.accept(legacy(None, tokens(1100, 700, 60)))
        m = self.a.metrics()
        self.assertEqual((m["input"], m["fresh"], m["output"]), (200, 400, 60))

    def test_suggestion_clears_when_work_changes(self):
        self.a.accept(command("compile", 1))
        self.a.accept(command("compile", 1))
        self.assertEqual(advice(self.a.metrics())[0], "loop")
        self.a.accept(command("pytest", 0, "2 passed"))
        self.assertEqual(advice(self.a.metrics())[0], "ok")
        self.a.edit()
        self.assertEqual(advice(self.a.metrics())[:2], ("recheck", 0))

    def test_legacy_session(self):
        a = self.a
        for _ in range(2):
            a.accept(legacy(tokens(700, 500), tokens(1200, 700)))
        for typ, kw in (
            (
                "function_call",
                {"name": "exec_command", "arguments": json.dumps({"cmd": "pytest"})},
            ),
            (
                "function_call_output",
                {"output": "Process exited with code 1\n1 failed, 3 passed"},
            ),
        ):
            a.accept(
                {
                    "type": "response_item",
                    "payload": {"type": typ, "call_id": "foo", **kw},
                }
            )
        m = a.metrics()
        self.assertEqual(
            (m["tools"], m["calls"], m["progress"]), (1, 1, "Check failed")
        )

    def test_reads_and_tool_dedup(self):
        a = self.a
        for i in range(4):
            row = command("cat a.py")
            row["payload"]["item"]["id"] = str(i)
            a.accept(row)
            a.accept(row)
        self.assertEqual(a.metrics()["tools"], 4)
        self.assertEqual(a.metrics()["rereads"], 3)
        self.assertEqual(advice(a.metrics())[0], "reread")
        a.accept(event("item_completed", item={"type": "FileChange"}))
        a.accept(command("cat a.py"))
        self.assertEqual(a.metrics()["rereads"], 3)
        self.assertEqual(a.metrics()["most_reads"], 1)

    def test_retries_and_check_freshness(self):
        a = self.a
        for i in range(4):
            a.accept(command("npm test", 1, "Tests: 1 failed, 4 passed"))
            self.assertEqual(
                advice(a.metrics())[:2],
                [("failed", 1), ("loop", 1), ("loop", 1), ("loop", 2)][i],
            )
        a.accept(command("npm test", 0, "Tests: 5 passed"))
        self.assertEqual(a.metrics()["retries"], 4)
        self.assertEqual(a.metrics()["streak"], 0)
        self.assertEqual(a.metrics()["progress"], "Check passed")
        a.accept(
            event("item_completed", item={"type": "FileChange", "status": "completed"})
        )
        a.accept(event("task_complete"))
        self.assertEqual(advice(a.metrics())[0], "recheck")
        self.assertIn("before edits", a.metrics()["tests"])

    def test_checks_after_heredocs(self):
        self.assertTrue(is_check("cat >test.py <<'PY'\npass\nPY\npython3 -m unittest"))
        self.assertTrue(is_check('cat <<-"END"\n\ttext\n\tEND\nnpm test'))
        self.assertFalse(is_check("cat <<EOF\npytest\nEOF\necho done"))
        self.assertFalse(is_check("cat <<EOF\n EOF\npytest\nEOF"))
        self.assertFalse(is_check("cat <<A <<B\nA\npytest\nB"))

    def test_recognition_excludes_documentation(self):
        for cmd in (
            "cargo test",
            "npm run test",
            "swift test",
            "node --test",
            "go test ./...",
            "cd repo && ~/.local/bin/codex-sift run -- python3 -m unittest -v",
            "./gradlew test",
            "python3 -m pytest",
        ):
            self.assertTrue(is_check(cmd), cmd)
        for cmd in (
            "cat tests/test_live.py",
            "echo 'pytest'",
            "grep unittest test_a.py",
            "python3 - <<'PY'\npytest\nPY",
        ):
            self.assertFalse(is_check(cmd), cmd)
        for line, expected in (
            ("Ran 2 tests in 0.1s\nOK", "2/2 passed"),
            ("Ran 3 tests in 0s\nOK (skipped=1)", "2/3 passed · 1 skipped"),
            ("# pass 3\n# fail 0", "3/3 passed"),
            ("Executed 3 tests, with 0 failures", "3/3 passed"),
            (
                "test result: ok. 2 passed; 0 failed; 1 ignored",
                "2/3 passed · 1 skipped",
            ),
            ("Build complete", "Unknown"),
            ("ok  example.com/module  0.021s", "Packages passed"),
            ("--- FAIL: TestParser (0.00s)\nFAIL\tmodule\t0.1s", "Failed"),
            ("The previous run had 1 failed example", "Unknown"),
        ):
            self.assertEqual(summary(line, 0), expected)
        self.a.accept(command("pytest", 0, "0 passed, 3 skipped"))
        self.assertEqual(self.a.metrics()["progress"], "Unverified")

    def test_alert_transitions(self):
        alerts = Alerts()
        normal = self.a.metrics()
        warn = dict(normal, pct=80)
        self.assertTrue(alerts.update(warn, 0)["notify"])
        self.assertFalse(alerts.update(warn, 30)["notify"])
        alerts.update(normal, 50)
        self.assertFalse(alerts.update(warn, 100)["notify"])
        self.assertTrue(alerts.update(dict(normal, pct=90), 105)["notify"])
        self.assertTrue(alerts.update(warn, 700)["notify"])
        self.assertFalse(Alerts().update(warn, 700, recent=False)["notify"])
        miss = dict(normal, cache=65, fresh=11000, samples=4)
        self.assertEqual(advice(miss)[0], "cache")
        self.assertEqual(advice(dict(miss, samples=3))[1], 0)
        self.assertEqual(advice(dict(normal, tools=40, calls=13))[0], "check")


class MonitorTests(unittest.TestCase):
    def test_same_inode_rewrite_and_growth(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rollout.jsonl"
            mon = Monitor(Path(d))
            with patch("codex_sift.live.locate", return_value=path):
                path.write_text(json.dumps(usage("a", 800, 100)) + "\n")
                self.assertEqual(mon.poll()["fresh"], 700)
                path.write_text(json.dumps(usage("b", 900, 100)) + "\n")
                self.assertEqual(mon.poll()["fresh"], 800)
                path.write_text(json.dumps(usage("larger", 1300, 100)) + "\n")
                self.assertEqual(mon.poll()["fresh"], 1200)
                with path.open("a") as out:
                    out.write(json.dumps(usage("c", 900, 300)) + "\n")
                self.assertEqual(mon.poll()["fresh"], 1800)
                self.assertEqual(mon.poll()["calls"], 2)

    def test_tail_rotation_and_privacy(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch.dict(os.environ, CODEX_HOME=d, CODEX_THREAD_ID=""),
        ):
            root = Path(d).resolve()
            store = Store(root, root / "state")
            mon = Monitor(root)
            self.assertIsNone(mon.poll())
            folder = root / "sessions/2026/01/01"
            folder.mkdir(parents=True)
            path = folder / "rollout-2026-01-01T12-12-12-abcdef.jsonl"
            meta = (
                json.dumps({"type": "session_meta", "payload": {"cwd": str(root)}})
                + "\n"
            )
            path.write_text(meta + "invalid\n" + json.dumps(usage()))
            self.assertEqual(mon.poll(force=True)["calls"], 0)
            with path.open("a") as out:
                out.write(
                    "\n" + json.dumps(command("cat secret_file", 0, "sensitive")) + "\n"
                )
            self.assertEqual(mon.poll()["calls"], 1)
            m = mon.poll()
            self.assertEqual((m["calls"], m["tools"]), (1, 1))
            publish(store, public_data(mon, m))
            live = store.path / "live.js"
            for private in ("secret_file", "sensitive", str(root), "abcdef"):
                self.assertNotIn(private, live.read_text())
            if os.name == "posix":
                self.assertEqual(live.stat().st_mode & 0o777, 0o600)
            path.write_text(meta)
            self.assertEqual(mon.poll()["calls"], 0)
            other = folder / "rollout-2026-01-01T12-13-12-123456.jsonl"
            other.write_text(meta + json.dumps(usage()) + "\n")
            self.assertEqual(mon.poll(force=True)["calls"], 1)
            self.assertEqual(Monitor(root, "abcdef").poll()["calls"], 0)
