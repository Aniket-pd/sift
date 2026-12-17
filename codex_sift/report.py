"""A network-free report built from counters and the user's explicit checkpoint only."""

import json
import webbrowser
from datetime import datetime
from importlib.resources import files

from .history import history, summarize
from .project import executable, read_note
from .store import atomic_write


def render(data, note, command):
    template = files("codex_sift").joinpath("report.html").read_text(encoding="utf-8")
    # Source and zipapp launchers may contain private checkout or install paths.
    if command not in (
        "~/.local/bin/codex-sift",
        "python3 ./sift",
        "python3 -m codex_sift",
        "python3 ./dist/codex-sift",
    ):
        command = "codex-sift"
    payload = dict(
        data,
        note=note,
        command=command,
        generated=datetime.now().astimezone().strftime("%d %b %Y · %H:%M %Z"),
    )
    # Keep JSON inert even if the note contains HTML or a script-closing string.
    encoded = (
        json.dumps(payload, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return template.replace("SIFT_DATA_HERE", encoded)


def make_report(store, data, launch=False, session=None):
    past = history(store, session)
    rows = past["turns"]
    past["filters"] = {}
    for key in ("observed", "task", "task_source"):
        for value in sorted({r[key] for r in rows if r[key]}):
            past["filters"][key + "." + value] = summarize(
                [r for r in rows if r[key] == value]
            )
    html = render({**data, "history": past}, read_note(store), executable())
    atomic_write(store.report, html.encode())
    if launch:
        webbrowser.open(store.report.as_uri())
    return store.report
