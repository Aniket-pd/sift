import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_sift.activity import Activity
from codex_sift.live import advice
from codex_sift.recommend import Advisor, catalog, preview, suggest
from codex_sift.store import Store
from tests.test_live import command, event
from tests.test_tasks import prompt

ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"
LUNA = "gpt-6-luna"
TERRA = "gpt-6.1-terra"
MODELS = {
    m: (("low", "medium", "high", "xhigh"), 250000) for m in (ASTRA, SOL, LUNA, TERRA)
}
BASE = {
    "model": ASTRA,
    "effort": "medium",
    "task": "feature",
    "task_confidence": "high",
}


def trial(model, n, cost, result="solved"):
    return dict(
        BASE,
        id=model + str(n),
        phase="completed",
        model=model,
        fresh=cost,
        output=100,
        outcome=result,
    )


class RecommendationTests(unittest.TestCase):
    def test_isolated_draft_policy(self):
        cases = (
            ("Fix a typo in the README", "docs", "light", LUNA, "low"),
            (
                "Deeply study from this repos learn from them and apply it",
                "feature",
                "complex",
                ASTRA,
                "high",
            ),
            (
                "Study these repos, do not implement changes",
                "research",
                "standard",
                SOL,
                "medium",
            ),
            (
                "Fix a typo and investigate data loss",
                "bugfix",
                "complex",
                ASTRA,
                "high",
            ),
            ("Add test coverage for sorting", "test", "standard", SOL, "medium"),
            (
                "Document this function\n> fix a deadlock",
                "docs",
                "standard",
                LUNA,
                "low",
            ),
        )
        with patch("codex_sift.recommend.catalog", return_value=MODELS):
            for text, task, scope, model, effort in cases:
                with self.subTest(text=text):
                    data = preview(text + "\n> PRIVATE_MARKER")
                    rec = data["recommendation"]
                    self.assertEqual((data["task"], data["complexity"]), (task, scope))
                    self.assertEqual((rec["model"], rec["effort"]), (model, effort))
                    self.assertEqual(rec["action"], "Draft")
                    self.assertNotIn("PRIVATE_MARKER", json.dumps(data))
            self.assertEqual(preview("go on")["recommendation"]["action"], "Wait")
            self.assertNotIn(
                "PRIVATE_MARKER", json.dumps(preview("Build PRIVATE_MARKER"))
            )

    def test_setup_errors_do_not_raise_effort(self):
        for code, output, expected in (
            (127, "sh: pytest: command not found", "dependency"),
            (1, "ModuleNotFoundError: No module named 'private_name'", "dependency"),
            (126, "permission denied", "permission"),
            (1, "npm error code EAI_AGAIN", "network"),
        ):
            a = Activity()
            for _ in range(3):
                a.accept(command("npm test", code, output))
            m = a.metrics()
            self.assertEqual(m["blocker"], expected)
            self.assertEqual(advice(m)[0], "setup")
            self.assertEqual(suggest(m, MODELS)["basis"], "setup")
            self.assertNotIn("private_name", json.dumps(m))
            a.accept(command("npm test", 0, "Tests: 3 passed"))
            self.assertIsNone(a.metrics()["blocker"])

    def test_retry_policy_uses_test_evidence(self):
        a = Activity()
        a.accept(event("task_started", turn_id="one", model=ASTRA, effort="high"))
        a.accept(prompt("Add a widget"))
        for _ in range(3):
            a.accept(command("grep -q missing x", 1))
        self.assertNotEqual(suggest(a.metrics(), MODELS)["basis"], "retries")
        a.accept(command("pytest", 1, "unexpected exit"))
        self.assertEqual(suggest(a.metrics(), MODELS)["basis"], "unverified")
        a.accept(command("pytest", 1, "1 failed, 5 passed in 1.0s"))
        self.assertEqual(suggest(a.metrics(), MODELS)["basis"], "check")
        a.accept(command("pytest -q", 1, "1 failed in 1.2s"))
        a.accept(command("cat a.py"))
        rec = suggest(a.metrics(), MODELS)
        self.assertEqual((rec["basis"], rec["effort"]), ("retries", "xhigh"))
        a.accept(command("pytest -q", 0, "5 passed in 1.0s"))
        self.assertEqual(a.metrics()["failed_checks"], 0)

    def test_cache_is_scoped_to_model(self):
        a = Activity()
        for model in (SOL, SOL, LUNA):
            a.token((30000, 29000 if model == SOL else 0, 10), {"model": model})
        self.assertEqual(a.metrics()["samples"], 1)
        self.assertEqual(a.metrics()["cache"], 0)
        self.assertEqual(a.metrics()["cached"], 58000)
        a.accept(event("task_started", turn_id="b", model=SOL, effort="medium"))
        self.assertIsNone(a.metrics()["cache"])

    def test_recovery_tries_effort_before_switching_models(self):
        m = dict(
            BASE, model=SOL, effort="low", failed_checks=1, progress="Check failed"
        )
        first = suggest(m, MODELS)
        self.assertEqual((first["model"], first["effort"]), (SOL, "medium"))
        second = suggest(dict(m, failed_checks=2), MODELS)
        self.assertEqual((second["model"], second["effort"]), (ASTRA, "high"))

    def test_supported_recovery_and_comparable_ratings(self):
        models = {ASTRA: (("low", "xhigh"), 300000)}
        self.assertEqual(suggest(BASE, models, demanding=True)["effort"], "xhigh")
        self.assertEqual(
            suggest(dict(BASE, effort="xhigh", progress="Check failed"), MODELS)[
                "effort"
            ],
            "xhigh",
        )
        rows = [trial(m, n, c) for m, c in ((SOL, 100), (ASTRA, 400)) for n in range(3)]
        for tag in ({"blocker": "network"}, {"complexity": "complex"}):
            self.assertEqual(
                suggest(BASE, MODELS, [dict(rows[0], **tag)] + rows[1:])["basis"],
                "task",
            )

    def test_task_rules(self):
        for task, model, effort in [
            ("docs", LUNA, "low"),
            ("maintenance", LUNA, "low"),
            ("feature", SOL, "medium"),
            ("design", TERRA, "medium"),
            ("bugfix", ASTRA, "high"),
            ("review", ASTRA, "high"),
            ("research", SOL, "medium"),
            ("workflow", TERRA, "low"),
        ]:
            rec = suggest(dict(BASE, task=task), MODELS)
            self.assertEqual((rec["model"], rec["effort"]), (model, effort))
        self.assertEqual(suggest(dict(BASE, model=SOL), MODELS)["action"], "Keep")

    def test_catalog_refresh_filters_and_support(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, CODEX_HOME=d):
            path = Path(d) / "models_cache.json"
            self.assertEqual(catalog(), {})
            path.write_text("{bad")
            self.assertEqual(catalog(), {})
            sample = {
                "slug": SOL,
                "visibility": "list",
                "supported_reasoning_levels": [{"effort": "low"}],
            }
            path.write_text(
                json.dumps(
                    {
                        "models": [
                            sample,
                            dict(sample, slug="gpt-7-sol", visibility="hide"),
                            dict(sample, slug="sk-private"),
                            dict(sample, slug="gpt-5-sol"),
                            None,
                        ]
                    }
                )
            )
            rec = suggest(BASE, catalog())
            self.assertEqual((rec["model"], rec["effort"]), (SOL, "low"))
            path.write_text(json.dumps({"models": []}))
            self.assertEqual(suggest(BASE, catalog())["action"], "Wait")

    def test_never_invent_a_model(self):
        self.assertEqual(suggest(BASE, {})["action"], "Wait")
        self.assertEqual(suggest(BASE, {"custom": (("low",), 50000)})["action"], "Wait")
        one = {ASTRA: MODELS[ASTRA]}
        self.assertEqual(suggest(BASE, one)["model"], ASTRA)
        self.assertEqual(suggest(dict(BASE, task=None), MODELS)["action"], "Wait")
        self.assertEqual(
            suggest(dict(BASE, task_confidence="low"), MODELS)["action"], "Wait"
        )

    def test_cache_and_context(self):
        m = dict(BASE, input=50000, cache=95, samples=8, effort="xhigh")
        rec = suggest(m, MODELS)
        self.assertEqual(
            (rec["basis"], rec["model"], rec["action"]),
            ("cache", ASTRA, "Adjust effort"),
        )
        self.assertEqual(rec["fresh_start"], "GPT-6.2 Sol · Medium")
        self.assertEqual(suggest(dict(m, cache=20), MODELS)["model"], SOL)
        self.assertEqual(
            suggest(dict(m, cache=20, input=240000), MODELS)["basis"], "context"
        )
        self.assertEqual(
            suggest(dict(m, model=LUNA, task="review"), MODELS)["model"], ASTRA
        )

    def test_failures_and_complexity(self):
        self.assertEqual(
            suggest(dict(BASE, progress="Check failed"), MODELS)["effort"], "high"
        )
        self.assertEqual(
            suggest(dict(BASE, streak=2, effort="high"), MODELS)["effort"], "xhigh"
        )
        a = Activity()
        a.accept(event("task_started", turn_id="a"))
        a.accept(prompt("Build a database migration for private_example_789"))
        with patch("codex_sift.recommend.catalog", return_value=MODELS):
            rec = Advisor(None).advise(a.metrics(), a.detector.demanding)
            self.assertEqual(rec["basis"], "complexity")
            self.assertNotIn("private_example", json.dumps(rec))
        a.reset("next")
        self.assertFalse(a.detector.demanding)

    def test_ratings_prioritize_success_then_tokens(self):
        rows = [trial(m, n, c) for m, c in ((SOL, 100), (ASTRA, 400)) for n in range(3)]
        self.assertEqual(suggest(BASE, MODELS, rows)["model"], SOL)
        rows[0]["outcome"] = "failed"
        rec = suggest(BASE, MODELS, rows)
        self.assertEqual((rec["basis"], rec["model"]), ("ratings", ASTRA))
        self.assertIn("3/3", rec["why"])
        self.assertEqual(
            suggest(dict(BASE, id=rows[1]["id"]), MODELS, rows)["basis"], "task"
        )
        self.assertEqual(
            suggest(dict(BASE, task="review"), MODELS, rows)["basis"], "task"
        )
        self.assertEqual(suggest(BASE, MODELS, rows, True)["basis"], "complexity")
        rows[4]["phase"] = "aborted"
        self.assertEqual(suggest(BASE, MODELS, rows)["basis"], "task")

    def test_history_only_on_rating_change(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("codex_sift.recommend.catalog", return_value=MODELS),
            patch("codex_sift.recommend.history", return_value={"turns": []}) as h,
        ):
            store = Store(Path(d), Path(d) / "state")
            advisor = Advisor(store)
            advisor.advise(BASE)
            h.assert_not_called()
            folder = store.path / "ratings"
            folder.mkdir(parents=True)
            for i in range(6):
                (folder / f"{i}.json").write_text("{}")
            advisor.advise(BASE)
            advisor.advise(BASE)
            h.assert_called_once()
