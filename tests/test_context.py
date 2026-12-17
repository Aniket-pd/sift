import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_sift.cli import parser
from codex_sift.project import checkpoint, configure
from codex_sift.report import make_report, render
from codex_sift.store import Store
from codex_sift.usage import analyze, counters, locate, snapshot, status


def tokens(total, hit, out=5):
    return {
        "input_tokens": total,
        "cached_input_tokens": hit,
        "output_tokens": out,
        "reasoning_output_tokens": 2,
        "total_tokens": total + out,
    }


def legacy(counts, total=None):
    return {
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "model_context_window": 1000,
                "last_token_usage": counts,
                "total_token_usage": total,
            },
        },
    }


def current(key, counts):
    return {
        "type": "token_usage_record",
        "payload": {"response_id": key, "usage": counts},
    }


class Counters(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "private repo"
        self.repo.mkdir()
        (self.repo / ".git").mkdir()
        self.logs = self.base / "home" / "sessions"
        self.store = Store(self.repo, self.base / "state")

    def write(self, events, key="abcdef01", root=None, extra=b""):
        p = self.logs / "2026/12/15" / f"rollout-2026-12-15T11-27-22-{key}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        header = {
            "type": "session_meta",
            "payload": {"cwd": str(root or self.repo), "base_instructions": "private"},
        }
        p.write_bytes(
            ("\n".join(json.dumps(x) for x in [header, *events]) + "\n").encode()
            + extra
        )
        return p

    def test_deduplication_and_privacy(self):
        c = tokens(100, 90)
        p = self.write(
            [
                {"type": "turn_context", "payload": {"turn_id": "x"}},
                {"type": "response_item", "payload": {"content": "must-not-escape"}},
                current("1", c),
                current("1", c),
                legacy(c, c),
                current("2", tokens(200, 90)),
                legacy(tokens(200, 90), tokens(300, 180, 10)),
            ],
            extra=b'{"type":"token_usage_record"',
        )
        d = analyze(p)
        self.assertEqual(
            (d["requests"], d["input"], d["cached"], d["fresh"], d["output"]),
            (2, 300, 180, 120, 10),
        )
        self.assertEqual((d["window"], d["cache_pct"], d["largest"]), (1000, 60, 1))
        self.assertNotIn("must-not-escape", json.dumps(d))
        self.assertNotIn(str(self.repo), json.dumps(d))

    def test_legacy_skips_duplicates(self):
        c = tokens(100, 90)
        result = analyze(
            self.write([legacy(c, c), legacy(c, c), legacy(c, tokens(200, 180, 10))])
        )
        self.assertEqual(result["requests"], 2)
        self.assertEqual(result["input"], 200)
        self.assertEqual(result["source"], "legacy")

    def test_invalid_usage_and_empty_session(self):
        self.assertIsNone(counters(tokens(100, 200)))
        self.assertIsNone(counters(tokens(-1, 0)))
        self.assertIsNone(analyze(self.write([legacy(None), current("0", {})])))
        self.assertIsNone(analyze(None))
        self.assertIn(
            "No readable",
            status(
                {
                    "usage": None,
                    "logs": {"shortened": 0, "checks": 0, "avoided": 0, "percent": 0},
                    "handoff": False,
                }
            ),
        )

    def test_checkout_isolation_and_current_selection(self):
        active = self.write([current("id", tokens(786, 123))])
        self.write([], key="abcdef02")
        self.write([], key="fedcba01", root=self.base / "private repo-other")
        with patch.dict(
            os.environ, CODEX_THREAD_ID="abcdef01", CODEX_HOME=str(self.base / "home")
        ):
            self.assertEqual(locate(self.repo, directory=self.logs), active)
            self.assertEqual(snapshot(self.store)["selection"], "current")
            self.assertEqual(snapshot(self.store)["usage"]["input"], 786)
            for bad in ("../abcdef", "fedcba01", "abcdef"):
                with self.assertRaises(ValueError):
                    locate(self.repo, session=bad, directory=self.logs)
        self.assertEqual(
            locate(self.repo, session="abcdef01", directory=self.logs), active
        )

    def test_no_private_data_or_code_in_report(self):
        active = self.write([current("id", tokens(786, 123))])
        self.store.record(
            {
                "at": "today",
                "id": "123456abc123",
                "status": 0,
                "raw": 2000,
                "sent": 100,
                "secret": "supersecret",
                "command": "do-not-include",
            }
        )
        with patch.dict(os.environ, CODEX_HOME=str(self.base / "home")):
            data = snapshot(self.store, "abcdef01")
        html = render(
            data, "</script><script>evil()</script>", f"python3 {self.repo}/sift"
        )
        for secret in [
            "<script>evil()",
            str(self.repo),
            str(active),
            "supersecret",
            "do-not-include",
        ]:
            self.assertNotIn(secret, html)
        self.assertIn("\\u003c/script", html)
        self.assertIn("Content-Security-Policy", html)
        self.assertNotIn("https://", html)

    def test_offline_report_keeps_note_and_omits_private_invocation(self):
        self.write([current("id", tokens(786, 123))])
        checkpoint(
            self.store,
            parser().parse_args(
                ["handoff", "--goal", "Review <tags>", "--next", "Run checks"]
            ),
        )
        private = "python3 ~/private-source/sift"
        with patch.dict(os.environ, CODEX_HOME=str(self.base / "home")):
            data = snapshot(self.store, "abcdef01")
            with patch("codex_sift.report.executable", return_value=private):
                page = make_report(self.store, data, session="abcdef01")
        html = page.read_text(encoding="utf-8")
        payload = json.loads(
            html.split('<script id="data" type="application/json">', 1)[1].split(
                "</script>", 1
            )[0]
        )
        self.assertEqual(payload["selection"], "selected")
        self.assertEqual(payload["command"], "codex-sift")
        self.assertIn("Review <tags>", payload["note"])
        self.assertNotIn("<tags>", html)
        self.assertNotIn("private-source", html)
        self.assertNotIn("abcdef01", html)
        installed = "~/.local/bin/codex-sift"
        self.assertIn(installed, render(data, "", installed))

    def test_reversible_project_instructions(self):
        path = self.repo / "AGENTS.md"
        original = "Existing content 🏔️\r\nand no final newline".encode()
        path.write_bytes(original)
        for _ in range(2):
            configure(self.repo, True, cmd="codex-sift")
        self.assertEqual(path.read_text().count("codex-sift:start"), 1)
        configure(self.repo, False)
        self.assertEqual(path.read_bytes(), original)
        configure(self.repo, True, cmd="codex-sift")
        path.write_bytes(path.read_bytes().replace(b"noninteractive", b"my"))
        with self.assertRaises(ValueError):
            configure(self.repo, False)

    def test_explicit_note_only(self):
        def run(*args):
            return checkpoint(self.store, parser().parse_args(["handoff", *args]))

        with self.assertRaises(ValueError):
            run()
        run(
            "--goal",
            "Simplify login",
            "--done",
            "Tests passed",
            "--file",
            "main.py",
            "--next",
            "Review",
        )
        self.assertIn("Tests passed", run())
        self.assertIn("main.py", run())
        with self.assertRaises(ValueError):
            run("--goal", "x", "--next", "z" * 8000)
        self.assertIn("Review", run())
        run("--clear")
        self.assertFalse(self.store.note.exists())
