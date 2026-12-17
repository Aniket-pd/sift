import json
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path

from codex_sift.panel import Panel
from codex_sift.store import Store


class PanelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.store = Store(root, root / "state")
        self.panel = Panel(self.store)
        self.addCleanup(self.panel.close)

    def request(self, route, host=None):
        conn = HTTPConnection("127.0.0.1", self.panel.server_port, timeout=3)
        try:
            conn.request("GET", route, headers={"Host": host} if host else {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    def test_local_routes_only(self):
        panel = self.panel
        self.assertEqual(panel.server_address[0], "127.0.0.1")
        self.assertEqual(panel.link.read_text(), panel.url)
        code, headers, html = self.request(panel.base)
        self.assertEqual(code, 200)
        self.assertIn(b"Live HUD", html)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        self.assertEqual(self.request(panel.base, "example.invalid")[0], 404)
        for path in (
            "/",
            "/metrics",
            panel.base + "report.html",
            panel.base + "../handoff.md",
        ):
            self.assertEqual(self.request(path)[0], 404)

    def test_new_reading_and_clear(self):
        panel = self.panel

        def read():
            code, _, data = self.request(panel.base + "metrics")
            self.assertEqual(code, 200)
            return json.loads(data)["task"]

        for pct in (31, 92):
            panel.update(
                {
                    "pct": pct,
                    "task": "test",
                    "command": "private",
                    "note": "secret",
                    "id": "hidden",
                    "unrelated": "private",
                }
            )
            self.assertEqual(read(), {"pct": pct, "task": "test"})
        panel.update(
            {
                "recommendation": {
                    "action": "Keep",
                    "setting": "Example · Medium",
                    "private": "excluded",
                    "why": ["unsafe"],
                }
            }
        )
        self.assertEqual(
            read()["recommendation"], {"action": "Keep", "setting": "Example · Medium"}
        )
        panel.update(None)
        self.assertEqual(read(), {})
