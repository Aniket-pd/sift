import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codex_sift.activity import Activity
from codex_sift.activity import test_command as is_check
from codex_sift.activity import test_summary as summary
from codex_sift.live import (
    Alerts,
    Monitor,
    advice,
    follow,
    public_data,
    publish,
    terminal,
    watch_view,
)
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

    def test_alerts_do_not_round_up_across_a_context_boundary(self):
        for used, displayed, reason in (
            (7999, 79.9, "ok"),
            (8000, 80.0, "context"),
            (8999, 89.9, "context"),
            (9000, 90.0, "near-limit"),
            (9999, 99.9, "near-limit"),
            (10000, 100.0, "near-limit"),
            (10001, 100.01, "near-limit"),
        ):
            with self.subTest(used=used):
                activity = Activity()
                activity.accept(
                    event("task_started", turn_id="t", model_context_window=10000)
                )
                activity.accept(usage(n=used))
                metrics = activity.metrics()
                self.assertEqual(metrics["pct"], displayed)
                self.assertEqual(advice(metrics)[0], reason)

    def test_new_window_does_not_reinterpret_previous_input(self):
        self.a.accept(usage("first", 690))
        self.a.accept(event("task_started", turn_id="second", model_context_window=500))
        pending = self.a.metrics()
        self.assertEqual((pending["calls"], pending["window"]), (0, 500))
        self.assertEqual((pending["input"], pending["pct"]), (0, None))
        self.assertEqual(advice(pending)[1], 0)
        self.assertEqual(self.a.records[-1][0], 690)
        self.a.accept(usage("second", 125, 50))
        self.assertEqual(self.a.metrics()["pct"], 25)

    def test_changed_model_waits_for_its_own_window(self):
        self.a.accept(event("task_started", turn_id="t", model="alpha"))
        self.a.accept(usage("first", 600))
        self.a.accept(event("task_started", turn_id="same", model="alpha"))
        self.assertEqual(self.a.metrics()["pct"], 60)
        self.a.accept(event("task_started", turn_id="next", model="beta"))
        pending = self.a.metrics()
        self.assertIsNone(pending["pct"])
        self.assertEqual(pending["window"], 0)
        self.assertIsNone(pending["cache"])
        self.a.accept(usage("second", 1500))
        self.assertEqual(self.a.metrics()["input"], 1500)
        self.assertIsNone(self.a.metrics()["pct"])
        self.a.accept(event("token_count", info={"model_context_window": 3000}))
        self.assertEqual(self.a.metrics()["pct"], 50)

    def test_new_window_preceding_model_name_is_preserved(self):
        self.a.accept(event("task_started", turn_id="t", model="alpha"))
        self.a.accept(usage("first", 900))
        self.a.accept(
            event("task_started", turn_id="second", model_context_window=2000)
        )
        self.a.accept(
            {"type": "turn_context", "payload": {"turn_id": "second", "model": "beta"}}
        )
        self.a.accept(usage("second", 1000))
        self.assertEqual(self.a.metrics()["pct"], 50)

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


class WatchViewTests(unittest.TestCase):
    def setUp(self):
        task = Activity()
        task.accept(event("task_started", turn_id="a", model_context_window=1000))
        task.accept(usage())
        self.m = Alerts().update(task.metrics(), 0)

    def test_narrow_and_wide_meter_and_warning(self):
        for columns, meter in [(40, "#########."), (80, "#" * 18 + "..")]:
            view = watch_view(self.m, columns)
            self.assertTrue(view.startswith(">_ sift   working"))
            self.assertIn(f"context [{meter}] 90.0%", view)
            self.assertIn("100 tokens left", view)
            self.assertIn("cache 66.7%", view)
            self.assertIn("retries 0", view)
            self.assertIn("! Context reached 90%.", view)
            self.assertLess(max(map(len, view.splitlines())), columns)
            self.assertEqual(
                re.sub(r"\033\[\d+m", "", watch_view(self.m, columns, True)), view
            )

    def test_unknown_stale_failed_and_over_limit(self):
        self.assertIn("Waiting for a local Codex session", watch_view(None, 40))
        pending = watch_view(dict(self.m, pct=None, window=0, cache=None), 40)
        self.assertIn("tokens left unknown", pending)
        self.assertIn("cache --", pending)
        stale = Alerts().update(
            dict(self.m, stale=True, recommendation={"action": "switch"}), 0
        )
        view = watch_view(stale, 40)
        self.assertIn("last known", view)
        self.assertIn("100 tokens left", view)
        self.assertNotIn("switch", view)
        self.assertNotIn("! ", view)
        failed = Alerts().update(
            dict(self.m, progress="Check failed", input=1120, pct=112), 0
        )
        view = watch_view(failed, 40)
        self.assertIn("[##########] 112.0%", view)
        self.assertIn("120 tokens over limit", view)
        self.assertIn("tests Check failed", view)
        self.assertIn("! The last test command failed.", view)
        almost = watch_view(dict(self.m, input=9999, window=10000, pct=100), 40)
        self.assertIn("[#########.] <100%", almost)
        self.assertIn("1 token left", almost)

    def test_wrap_and_strip_terminal_controls_from_data(self):
        m = dict(
            self.m,
            model="x" * 80,
            tests="ok\n\033[2J",
            advice="\r\a\x9b",
            recommendation={"why": "\033]0;title\a"},
        )
        view = watch_view(m, 40)
        self.assertLess(max(map(len, view.splitlines())), 40)
        self.assertTrue(all(c.isprintable() or c == "\n" for c in view))

    def capture(self, frames, tty=True, once=False, as_json=False, sizes=(80,), **env):
        out = io.StringIO()
        args = SimpleNamespace(session="abcdef", once=once, json=as_json)
        with (
            patch("codex_sift.live.Monitor") as monitor,
            patch("codex_sift.live.publish"),
            patch("codex_sift.live.sys.stdout", out),
            patch.object(out, "isatty", return_value=tty),
            patch.dict(os.environ, {"TERM": "xterm", **env}, clear=True),
            patch(
                "codex_sift.live.shutil.get_terminal_size",
                side_effect=[os.terminal_size((w, 24)) for w in sizes],
            ),
            patch(
                "codex_sift.live.time.sleep",
                side_effect=[None] * (len(frames) - 1) + [StopIteration],
            ),
        ):
            monitor.return_value.poll.side_effect = frames
            store = SimpleNamespace(root=Path("/example"))
            if once:
                self.assertEqual(follow(store, args), 0)
            else:
                with self.assertRaises(StopIteration):
                    follow(store, args)
        return out.getvalue()

    def test_plain_redirect_and_json_unchanged(self):
        plain = (
            "Sift · Working · turn 1 · 1 requests\n"
            "unknown · unknown effort · Unclassified\n"
            "Context 90.0%   Cache 66.7%   Fresh 300   Output 5\n"
            "Tools 0   Repeat reads 0   Retries 0   Tests Unknown\n"
            "No check seen · Context reached 90%. Save a short handoff before the next major change.\n"
        )
        self.assertEqual(self.capture([self.m], tty=False), plain)
        self.assertEqual(self.capture([self.m], once=True), plain)
        self.assertEqual(
            self.capture([self.m], as_json=True), json.dumps(self.m) + "\n"
        )

    def test_interactive_redraw_color_and_resize(self):
        first = watch_view(None, 80, True)
        result = self.capture([None, self.m], sizes=(80, 80))
        self.assertTrue(result.startswith(first + "\n\033[2A\r\033[J"))
        self.assertIn("\033[31m", result)
        self.assertNotIn("\033[2J", result)
        self.assertTrue(result.endswith("\a"))
        for env in ({"NO_COLOR": ""}, {"TERM": "dumb"}, {"TERM": ""}):
            self.assertEqual(self.capture([None], **env), watch_view(None, 80) + "\n")
        resized = self.capture([self.m, self.m], sizes=(80, 40), NO_COLOR="1")
        self.assertIn("[#########.]", resized)
        self.assertNotIn("\033", resized)
        self.assertEqual(resized.count("\a"), 1)


class MonitorTests(unittest.TestCase):
    def test_stale_turn_keeps_last_reading_and_recovers_on_append(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rollout.jsonl"
            mon = Monitor(Path(d))
            start = event("task_started", turn_id="one", model_context_window=1000)
            path.write_text(json.dumps(start) + "\n" + json.dumps(usage()) + "\n")
            modified = 1_700_000_000
            os.utime(path, (modified, modified))
            with (
                patch("codex_sift.live.locate", return_value=path),
                patch("codex_sift.live.time.time") as now,
                patch.object(mon.advisor, "advise", return_value={"action": "Keep"}),
            ):
                now.return_value = modified + 1799
                fresh = mon.poll()
                self.assertTrue(fresh["active"])
                self.assertFalse(fresh["stale"])
                self.assertEqual(fresh["reason"], "near-limit")
                now.return_value += 1
                stale = mon.poll()
                self.assertTrue(stale["stale"])
                self.assertEqual(stale["source_age_seconds"], 1800)
                self.assertEqual(stale["phase"], "unfinished")
                self.assertFalse(stale["active"])
                self.assertTrue(mon.activity.running)
                self.assertEqual((stale["input"], stale["pct"]), (900, 90))
                self.assertEqual((stale["reason"], stale["level"]), ("stale", 0))
                self.assertFalse(stale["notify"])
                self.assertIsNone(stale["recommendation"])
                self.assertIn("Last known", terminal(stale))
                view = public_data(mon, stale)["task"]
                self.assertTrue(view["stale"])
                self.assertNotIn("source_age_seconds", view)
                with path.open("a") as out:
                    out.write(json.dumps(usage("two", 200, 100)) + "\n")
                os.utime(path, (now.return_value, now.return_value))
                resumed = mon.poll()
                self.assertFalse(resumed["stale"])
                self.assertTrue(resumed["active"])
                self.assertEqual(resumed["pct"], 20)
                self.assertEqual(resumed["calls"], 2)
                self.assertIsNotNone(resumed["recommendation"])

    def test_terminal_phases_and_future_clock_are_not_stale(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rollout.jsonl"
            for end in ("task_complete", "turn_aborted"):
                with self.subTest(end=end):
                    mon = Monitor(Path(d))
                    records = [event("task_started"), usage(), event(end)]
                    path.write_text("".join(json.dumps(row) + "\n" for row in records))
                    with (
                        patch("codex_sift.live.locate", return_value=path),
                        patch("codex_sift.live.time.time") as now,
                        patch.object(mon.advisor, "advise", return_value=None),
                    ):
                        now.return_value = path.stat().st_mtime - 30
                        self.assertEqual(mon.poll()["source_age_seconds"], 0)
                        now.return_value += 86400
                        m = mon.poll()
                        self.assertFalse(m["stale"])
                        self.assertFalse(m["active"])

    def test_age_alone_does_not_trigger_extra_writes_between_heartbeats(self):
        args = SimpleNamespace(session="abcdef", once=False, json=True)
        store = SimpleNamespace(root=Path("/example"))
        with (
            patch("codex_sift.live.Monitor") as monitor,
            patch("codex_sift.live.time.monotonic", side_effect=[0, 2, 10, 10]),
            patch(
                "codex_sift.live.time.sleep", side_effect=[None, None, StopIteration]
            ),
            patch("codex_sift.live.publish") as write,
            patch("builtins.print") as emit,
        ):
            monitor.return_value.poll.side_effect = [
                {"source_age_seconds": age, "stale": False} for age in (0, 2, 10)
            ]
            with self.assertRaises(StopIteration):
                follow(store, args)
            self.assertEqual(write.call_count, 2)
            self.assertEqual(
                [
                    json.loads(c.args[0])["source_age_seconds"]
                    for c in emit.call_args_list
                ],
                [0, 10],
            )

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
