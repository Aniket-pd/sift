import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build
from codex_sift.activity import Activity
from codex_sift.history import history, save_label
from codex_sift.live import Monitor
from codex_sift.store import Store
from tests.test_context import current, legacy, tokens
from tests.test_live import command, event


def turn(tid, model="alpha", effort="medium", hit=50, finish="task_complete"):
    start = event("task_started", turn_id=tid)
    start["timestamp"] = "2026-12-15T01:02:03Z"
    ctx = {
        "type": "turn_context",
        "payload": {"turn_id": tid, "model": model, "effort": effort},
    }
    response = current("r-" + tid, tokens(100, hit, 5))
    response["payload"]["turn_id"] = tid
    return [start, ctx, response] + ([event(finish, turn_id=tid)] if finish else [])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "repo"
        (self.root / ".git").mkdir(parents=True)
        self.dir = self.base / "sessions/2026/12/15"
        self.dir.mkdir(parents=True)
        env = patch.dict(
            os.environ,
            CODEX_HOME=str(self.base),
            XDG_STATE_HOME=str(self.base / "state"),
            CODEX_THREAD_ID="",
        )
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.root)

    def write(self, events, name="abcdef01", root=None, source="cli"):
        path = self.dir / f"rollout-2026-12-15T01-02-03-{name}.jsonl"
        meta = {
            "type": "session_meta",
            "payload": {"source": source, "cwd": str(root or self.root)},
        }
        path.write_text("".join(json.dumps(e) + "\n" for e in [meta, *events]))
        return path

    def test_explicit_session_without_session_directory(self):
        with patch.dict(os.environ, CODEX_HOME=str(self.base / "missing")):
            self.assertEqual(history(self.store)["turns"], [])
            with self.assertRaisesRegex(ValueError, "No Codex sessions"):
                history(self.store, session="abcdef")

    def test_gui_root_alias_and_cli_find_the_same_history(self):
        alias = self.base / "link"
        alias.symlink_to(self.root, target_is_directory=True)
        self.write(turn("sample"))
        watcher = Store(exact_root=alias)
        self.assertEqual(watcher.path, self.store.path)
        self.assertEqual(len(history(watcher)["turns"]), 1)

    def test_totals_switches_and_medians(self):
        first = turn("first")
        self.write(
            first[:-1]
            + [first[2], current("another", tokens(80, 60, 10)), first[-1]]
            + turn("two", hit=85)
            + turn("three", effort="high", hit=75)
            + turn("four", "beta", "high", 0)
        )
        h = history(self.store)
        self.assertEqual(len(h["turns"]), 4)
        m = h["models"][0]
        self.assertEqual(
            (
                m["turns"],
                m["fresh"],
                m["cached"],
                m["median_fresh"],
                m["median_output"],
            ),
            (2, 85, 195, 42.5, 10),
        )
        self.assertEqual(
            [(d["change"], d["median_fresh"]) for d in h["changes"]],
            [("same", 15), ("effort", 25), ("model", 100)],
        )
        self.assertEqual(h["changes"][-1]["zero_cache"], 1)

    def test_incomplete_or_aborted_never_scored(self):
        self.write(turn("a", finish="turn_aborted") + turn("b", finish=None))
        h = history(self.store)
        self.assertEqual(h["models"], [])
        live = Monitor(self.root).poll()
        self.assertEqual((live["model"], live["effort"]), ("alpha", "medium"))
        self.assertIn(live["id"], {r["id"] for r in h["turns"]})
        with self.assertRaises(ValueError):
            save_label(self.store, live["id"], outcome="solved")

    def test_private_ratings_are_optional_and_reversible(self):
        events = turn("secret-turn-id")
        events.insert(
            -1, command("pytest ../secret-name", 0, "sensitive output\n4 passed")
        )
        self.write(events)
        h = history(self.store)
        self.assertEqual((h["models"][0]["passed"], h["models"][0]["rated"]), (1, 0))
        key = h["turns"][0]["id"]
        save_label(self.store, key, task="bugfix")
        save_label(self.store, key, outcome="partial")
        h = history(self.store, task="bugfix")
        self.assertEqual((h["models"][0]["rated"], h["models"][0]["solved"]), (1, 0))
        self.assertEqual(history(self.store, task="test")["turns"], [])
        for secret in (
            "sensitive",
            "secret-name",
            "secret-turn-id",
            str(self.root),
            "abcdef01",
        ):
            self.assertNotIn(secret, json.dumps(h))
        path = self.store.path / "ratings" / (key + ".json")
        if os.name == "posix":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(save_label(self.store, key, task="clear", outcome="clear"), {})
        self.assertFalse(path.exists())
        with self.assertRaises(ValueError):
            save_label(self.store, "../../unexpected", outcome="failed")

    def test_classification_in_live_history_and_private_report(self):
        from codex_sift.report import make_report
        from codex_sift.usage import snapshot
        from tests.test_tasks import prompt

        rows = turn("a")
        rows.insert(2, prompt("Fix the private_project_password_field in settings"))
        self.write(rows)
        mon = Monitor(self.root, store=self.store)
        live = mon.poll()
        self.assertEqual(live["task"], "bugfix")
        past = history(self.store, task="bugfix")
        self.assertEqual(past["turns"][0]["task_reason"], live["task_reason"])
        self.assertFalse((self.store.path / "ratings").exists())
        page = make_report(self.store, snapshot(self.store)).read_text()
        self.assertNotIn("private_project_password_field", page + json.dumps(past))
        self.assertIn("task.bugfix", page)
        save_label(self.store, live["id"], task="review", outcome="partial")
        self.assertEqual(mon.poll()["task_source"], "manual")
        self.assertEqual(mon.poll()["task"], "review")
        follow = turn("b")
        follow.insert(2, prompt("ok go on"))
        self.write(rows + follow)
        self.assertEqual(mon.poll()["task"], "review")
        self.assertEqual(len(history(self.store, task="review")["turns"]), 2)
        save_label(self.store, live["id"], task="clear")
        changed = history(self.store, task="bugfix")["turns"]
        self.assertEqual(len(changed), 2)
        self.assertEqual(
            next(r for r in changed if r["id"] == live["id"])["outcome"], "partial"
        )

    def test_scope_and_forks(self):
        self.write(turn("first"))
        self.write(turn("first") + turn("second"), name="11223344")
        self.write(turn("outside"), name="bbccdd00", root=self.base)
        self.write(turn("child"), name="00aabbcc", source={"subagent": {}})
        self.write(turn("third", model="beta"), name="eeddaa77")
        h = history(self.store)
        self.assertEqual(len(h["turns"]), 3)
        self.assertEqual([d["change"] for d in h["changes"]], ["same"])
        self.assertEqual(len(history(self.store, session="abcdef")["turns"]), 1)

    def test_legacy_unknown_and_modern_precedence(self):
        old = [
            event("task_started", turn_id="old"),
            legacy(tokens(200, 90)),
            event("task_complete"),
        ]
        self.write(old)
        row = history(self.store)["turns"][0]
        self.assertEqual(
            (row["model"], row["effort"], row["fresh"]), ("unknown", "unknown", 110)
        )
        p = self.write(old + turn("new"))
        with p.open("ab") as f:
            f.write(b'bad json\n{"type":"token_usage_record"')
        h = history(self.store)
        self.assertEqual(len(h["turns"]), 1)
        self.assertEqual(h["turns"][0]["fresh"], 50)
        self.assertFalse(h["changes"])

    def test_metadata_safety_and_mixed_turns(self):
        a = Activity()
        for event_row in turn("one", "</script>", "bad-label", finish=None):
            a.accept(event_row)
        self.assertEqual(
            (a.metrics()["model"], a.metrics()["effort"]), ("unknown", "unknown")
        )
        for name in ("small", "large"):
            event_row = current(name, tokens(100, 50))
            event_row["payload"]["model"] = name
            a.accept(event_row)
        self.assertEqual(a.metrics()["model"], "mixed")
        a.accept(event("task_started", turn_id="new"))
        self.assertEqual(a.metrics()["model"], "unknown")

    def test_token_turn_ids_without_context_and_late_duplicate(self):
        one = turn("a")[2]
        two = turn("b")[2]
        one["payload"].update(model="alpha", reasoning_effort="low")
        two["payload"].update(model="alpha", reasoning_effort="high")
        self.write([one, two, one])
        h = history(self.store)
        self.assertEqual(len(h["turns"]), 2)
        changed = next(r for r in h["turns"] if r["change"])
        self.assertEqual(changed["previous"]["effort"], "low")
        self.assertEqual(changed["effort"], "high")
        self.assertEqual(changed["change"], "effort")

    def test_missing_usage_turn_breaks_adjacency(self):
        self.write(
            turn("t1")
            + [event("task_started", turn_id="gap"), event("task_complete")]
            + turn("t3", model="beta")
        )
        self.assertEqual(history(self.store)["changes"], [])

    def test_zipapp_cli_label_report_and_watcher(self):
        self.write(turn("a"))
        self.write(turn("b", model="other"), name="13334444")
        cli = build.build(self.base / "cli")

        def run(*args):
            return subprocess.check_output(
                [sys.executable, str(cli), *args], text=True, cwd=self.root
            )

        h = json.loads(run("history", "--session", "abcdef", "--json"))
        key = h["turns"][0]["id"]
        run("label", key, "--task", "review", "--outcome", "solved")
        m = json.loads(run("watch", "--once", "--session", "abcdef", "--json"))
        self.assertEqual((m["task"], m["outcome"]), ("review", "solved"))
        self.assertIn(
            "1 measured turn", run("history", "--task", "review", "--limit", "0")
        )
        html = Path(run("report", "--session", "abcdef").strip()).read_text()
        data = json.loads(
            html.split('<script id="data" type="application/json">')[1].split(
                "</script>"
            )[0]
        )
        self.assertEqual(data["history"]["models"][0]["solved"], 1)
        self.assertEqual(data["history"]["threads"], 1)
        self.assertIn("task.review", data["history"]["filters"])
