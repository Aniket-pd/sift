"""Optional loopback-only view of the most recent Sift reading."""

import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files

from .store import atomic_write

FIELDS = (
    "active",
    "turn",
    "calls",
    "input",
    "window",
    "pct",
    "cache",
    "fresh",
    "output",
    "tools",
    "rereads",
    "retries",
    "progress",
    "tests",
    "task",
    "task_source",
    "task_confidence",
    "complexity",
    "level",
    "reason",
    "advice",
    "model",
    "effort",
)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Do not log the private link.

    def do_GET(self):
        panel = self.server
        if self.headers.get("Host") != panel.host:
            self.send_error(404)
            return
        if self.path == panel.base:
            payload, mime = panel.html, "text/html"
        elif self.path == panel.base + "metrics":
            payload, mime = panel.reading, "application/json"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(payload)


class Panel(ThreadingHTTPServer):
    def __init__(self, store):
        self.html = files("codex_sift").joinpath("panel.html").read_bytes()
        self.reading = b"{}"
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.base = "/" + secrets.token_urlsafe(24) + "/"
        self.url = "http://" + self.host + self.base
        self.link = store.path / "panel.url"
        atomic_write(self.link, self.url.encode())
        self.worker = threading.Thread(target=self.serve_forever, daemon=True)
        self.worker.start()

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(4)
        return sock, address

    def update(self, metrics):
        safe = {k: metrics[k] for k in FIELDS if metrics and k in metrics}
        rec = (metrics or {}).get("recommendation")
        if isinstance(rec, dict):
            safe["recommendation"] = {
                k: rec[k]
                for k in ("action", "setting", "why", "fresh_start")
                if isinstance(rec.get(k), str)
            }
        self.reading = json.dumps({"time": int(time.time()), "task": safe}).encode()

    def close(self):
        self.shutdown()
        self.server_close()
        if self.link.is_file() and self.link.read_text() == self.url:
            self.link.unlink(missing_ok=True)
