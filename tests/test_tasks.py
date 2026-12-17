import json
import unittest

from codex_sift.activity import Activity
from codex_sift.tasks import TaskDetector, display_task
from tests.test_live import command, event


def prompt(text, role="user"):
    return {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": role,
            "content": [{"type": "input_text", "text": text}],
        },
    }


def user_item(text):
    return event(
        "item_completed",
        item={"type": "UserMessage", "content": [{"type": "text", "text": text}]},
    )


def change(name, op="update"):
    return event(
        "item_completed",
        item={
            "type": "FileChange",
            "status": "completed",
            "changes": {name: {"type": op}},
        },
    )


def classify(*events):
    a = Activity()
    a.accept(event("task_started", turn_id="t"))
    for row in events:
        a.accept(row)
    return a.metrics()


class IntentTests(unittest.TestCase):
    def test_language_independent_requests(self):
        examples = {
            "feature": [
                "Add a CSV export button and tests",
                "Build a Rust CLI",
                "make it automatically choose the best model",
                "Implement this design in SwiftUI",
                "Write a function to test whether x is odd",
            ],
            "bugfix": [
                "Fix the failing pytest suite",
                "Debug a race in Kotlin",
                "The app crashes on launch",
                "Build failed on CI",
                "I get a TypeError in Node",
            ],
            "test": [
                "Write integration tests for the parser",
                "Run npm test",
                "Add coverage for the API",
            ],
            "review": [
                "Review this PR for bugs",
                "Audit the patch",
                "Look over the diff",
            ],
            "refactor": [
                "Refactor the SQL query",
                "Clean up this class",
                "Extract a Go interface",
            ],
            "docs": [
                "Update README.md",
                "Document the plugin API",
                "Write a setup guide",
            ],
            "design": [
                "Show me a mockup first",
                "Change the button color",
                "Redesign the settings panel",
            ],
            "maintenance": [
                "commit the changes",
                "Upgrade dependencies",
                "Open a pull request",
            ],
            "explain": [
                "Explain how to fix this",
                "Why did this happen?",
                "Walk me through the code",
            ],
            "workflow": ["Open the dashboard", "Upload this file", "Fill out the form"],
            "research": [
                "Research available libraries",
                "Compare SQLite and Postgres",
                "Brainstorm ways to reduce token usage",
            ],
        }
        for kind, texts in examples.items():
            for text in texts:
                with self.subTest(text=text):
                    m = classify(prompt(text))
                    self.assertEqual(m["task"], kind)
                    self.assertEqual(m["task_source"], "request")

    def test_request_precedes_incidental_work(self):
        text = "Please add pagination to the API"
        m = classify(
            prompt(text),
            user_item(text),
            change("README.md"),
            command("pytest", 0, "8 passed"),
        )
        self.assertEqual(
            (m["task"], m["tools"], m["task_confidence"]), ("feature", 2, "high")
        )
        self.assertIsNone(m["outcome"])
        self.assertIn("auto", display_task(m))

    def test_input_boundaries_and_negation(self):
        metadata = [
            prompt("fix this", "assistant"),
            prompt("implement this", "developer"),
            prompt("# AGENTS.md instructions\nReview everything"),
            prompt("<environment_context>fix bug</environment_context>"),
            prompt(
                "## Files mentioned by the user:\n# fix-bug.md\n## My request:\nExplain this"
            ),
            prompt("~~~", "tool"),
        ]
        self.assertEqual(classify(*metadata)["task"], "explain")
        for s in [
            "# Files mentioned by the user:\n## Design.md\n## My request:\n<image name='Fix it'></image>",
            "> refactor this\n\x60\x60\x60py\nbuild()\n\x60\x60\x60",
            "https://example.invalid/fix",
            "<turn_aborted>please implement",
        ]:
            self.assertIsNone(classify(prompt(s))["task"])
        self.assertEqual(
            classify(prompt("Don't implement this, just explain the idea."))["task"],
            "explain",
        )
        self.assertEqual(
            classify(command("echo example", 0, "Please fix the login error"))[
                "task_source"
            ],
            "unknown",
        )

    def test_formats_and_steering(self):
        question = '<send_user_message_question_reply>\n[{"questionItemId":"Implement now?","answer":"Show a mockup first"}]\n</send_user_message_question_reply>'
        for msg in [
            prompt("redesign the page"),
            user_item("redesign the page"),
            event("user_message", message="redesign the page"),
        ]:
            self.assertEqual(classify(msg)["task"], "design")
        self.assertEqual(
            classify(prompt("Build this"), user_item(question))["task"], "design"
        )

    def test_action_typo_precedes_relative_clause(self):
        reply = '<send_user_message_question_reply>[{"answer":"I want to integradte the widget into the editor which I use"}]</send_user_message_question_reply>'
        m = classify(user_item(reply))
        self.assertEqual((m["task"], m["task_confidence"]), ("feature", "medium"))
        self.assertEqual(
            classify(prompt("Please refacttor the parser"))["task"], "refactor"
        )
        self.assertEqual(
            classify(prompt("Explain how to implemment paging"))["task"], "explain"
        )
        self.assertIsNone(classify(prompt("Don't integratte it yet"))["task"])
        self.assertIsNone(classify(prompt("Integrated tools"))["task"])

    def test_carry_only_when_requested_and_completed(self):
        def follow(text, end="task_complete"):
            return classify(
                prompt("Fix pagination"),
                event(end),
                event("task_started", turn_id="t2"),
                prompt(text),
            )

        self.assertEqual(follow("ok go on")["task"], "bugfix")
        self.assertEqual(follow("Continue")["task_source"], "follow-up")
        self.assertIsNone(follow("ok go on", "turn_aborted")["task"])
        self.assertIsNone(follow("something unrelated")["task"])
        self.assertIsNone(classify(prompt("continue"))["task"])
        self.assertEqual(follow("ok go on, now review the patch")["task"], "review")

    def test_follow_up_updates_after_actual_work(self):
        setup = [
            prompt("Explain this idea"),
            event("task_complete"),
            event("task_started", turn_id="t2"),
            prompt("ok go ahead"),
        ]
        self.assertEqual(classify(*setup)["task"], "explain")
        self.assertEqual(
            classify(*setup, change("lib/src.ts", "add"))["task"], "feature"
        )
        self.assertEqual(classify(*setup, change("docs/how-to.rst"))["task"], "docs")

    def test_fallback_evidence(self):
        self.assertEqual(classify(change("parser_test.go"))["task"], "test")
        self.assertEqual(classify(change("x.spec.ts"))["task"], "test")
        self.assertEqual(classify(change("Tests/Foo.swift"))["task"], "test")
        self.assertIsNone(classify(change("foo.swift"))["task"])
        self.assertEqual(
            classify(
                event(
                    "item_completed", item={"type": "Extension", "kind": "web.search"}
                )
            )["task"],
            "research",
        )
        self.assertEqual(classify(command("git commit -m note"))["task"], "maintenance")
        failed = command("pytest", 1, "1 failed")
        passed = command("pytest", 0, "1 passed")
        self.assertEqual(classify(failed, change("app.py"), passed)["task"], "bugfix")
        self.assertIsNone(classify(change("app.py"), failed, passed)["task"])

    def test_no_source_text_retained(self):
        secret = "private_user_identifier_12345678"
        d = TaskDetector()
        d.message("Please fix " + secret)
        d.item({"type": "FileChange", "changes": {secret + ".py": {"type": "add"}}})
        self.assertNotIn(secret, repr(vars(d)))
        self.assertNotIn(secret, json.dumps(classify(prompt("Please fix " + secret))))
