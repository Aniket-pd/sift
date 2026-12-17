"""Preview noisy builds and tests. Retrieve the original lines without a rerun."""

import argparse
import json
import os
import sys

from . import __version__
from .history import OUTCOMES, TASKS, describe, history, save_label
from .logs import LIMIT, capture, show
from .project import checkpoint, configure, executable
from .store import Store
from .usage import snapshot, status


def bounds(parser):
    parser.add_argument(
        "--limit",
        type=int,
        default=LIMIT,
        help="Preview bytes, 512–65536 (default: %(default)s)",
    )


def parser():
    cmd = executable()
    p = argparse.ArgumentParser(
        prog="codex-sift",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Quick start\n"
            f"  {cmd} demo\n"
            f"  {cmd} run -- python3 -m unittest -v\n"
            f"  {cmd} show ID --find 'AssertionError'\n\n"
            "Shortened output includes a local log ID. Use it in this checkout.\n"
            "Saved logs can contain secrets. Avoid commands that print credentials."
        ),
    )
    p.add_argument("--version", action="version", version=__version__)
    commands = p.add_subparsers(
        dest="action", required=True, metavar="COMMAND", title="commands"
    )
    example = commands.add_parser(
        "demo",
        help="Try a preview and lookup with a temporary example",
        description="Try a synthetic test log or the offline HUD. No project or account needed.",
    )
    example.add_argument(
        "--hud",
        metavar="FILE.html",
        help="Write an interactive HUD demo with sample data to a new HTML file",
    )
    run = commands.add_parser(
        "run",
        help="Capture a test or build, preserving its exit code",
        description=(
            "Run a noninteractive command and combine stdout and stderr. "
            "Use -- before the command. Sift keeps shortened logs locally."
        ),
        epilog=f"Example: {cmd} run --limit 1200 -- python3 -m unittest -v",
    )
    run.add_argument("argv", nargs=argparse.REMAINDER, help="-- command [args...]")
    stdin = commands.add_parser(
        "filter",
        help="Summarize a log from stdin",
        description=(
            "Read a log from stdin. Use run to preserve the command's exit code."
        ),
        epilog=f"Example: {cmd} filter < build.log",
    )
    for sub in (run, stdin):
        bounds(sub)
        sub.add_argument(
            "--no-store",
            action="store_true",
            help="Use temporary storage only. No saved log, ID or counter entry.",
        )
        sub.add_argument(
            "--json",
            action="store_true",
            help="Return a JSON receipt including the preview text.",
        )
    view = commands.add_parser(
        "show",
        help="Look up saved lines without rerunning",
        description="Read a shortened run's original log in the same checkout.",
        epilog=f"Example: {cmd} show ID --find AssertionError -C 2",
    )
    view.add_argument("id", help="12-character ID from a shortened preview")
    options = view.add_mutually_exclusive_group()
    options.add_argument(
        "--lines", metavar="A:B", help="Single line or inclusive range, starting at 1"
    )
    options.add_argument("--find", help="Case-insensitive literal search")
    view.add_argument(
        "-C",
        "--context",
        type=int,
        metavar="N",
        help="Include up to N lines before and after each --find match (0–20). > marks matches.",
    )
    options.add_argument(
        "--raw", action="store_true", help="Write the original bytes to stdout"
    )
    bounds(view)
    draft = commands.add_parser(
        "preview", help="Suggest a setting from a draft on stdin"
    )
    draft.add_argument("--json", action="store_true")
    hist = commands.add_parser(
        "history",
        help="Compare models and reasoning effort across this project's turns",
    )
    hist.add_argument("--session", help="Limit history to a session ID prefix")
    hist.add_argument(
        "--task",
        choices=TASKS,
        help="Filter by detected or manually assigned task type",
    )
    hist.add_argument("--json", action="store_true", help="Include every turn as JSON")
    hist.add_argument(
        "--limit", type=int, default=8, help="Recent rows in text output, default 8"
    )
    rating = commands.add_parser(
        "label", help="Record a task type or outcome for a measured turn"
    )
    rating.add_argument("id", help="Exact 12-character ID from history")
    rating.add_argument("--task", choices=(*TASKS, "clear"))
    rating.add_argument("--outcome", choices=(*OUTCOMES, "clear"))
    for sub in (hist, rating):
        sub.add_argument("--project-root", help="Use this exact checkout path")
    watcher = commands.add_parser(
        "watch", help="Follow the latest Codex task in this checkout"
    )
    watcher.add_argument(
        "--session", help="Pin a thread ID prefix instead of following new chats"
    )
    watcher.add_argument(
        "--panel",
        action="store_true",
        help="Enable a private loopback HUD for this watcher",
    )
    watcher.add_argument("--project-root", help="Use this exact checkout path")
    watcher.add_argument(
        "--json", action="store_true", help="Output newline-delimited metrics"
    )
    watcher.add_argument(
        "--once", action="store_true", help="Take one reading and exit"
    )
    for cmd in ("status", "report"):
        sub = commands.add_parser(
            cmd,
            help="Show token counters"
            if cmd == "status"
            else "Write a private offline HTML report",
        )
        sub.add_argument(
            "--session",
            help="Select a local Codex session in this checkout by ID prefix",
        )
        sub.add_argument("--project-root", help="Use this exact checkout path")
        if cmd == "report":
            sub.add_argument("--open", action="store_true", help="Open in your browser")
        else:
            sub.add_argument(
                "--json", action="store_true", help="Machine-readable counts"
            )
    note = commands.add_parser(
        "handoff", help="Read or replace the project's short continuation note"
    )
    note.add_argument("--goal")
    for flag in ("done", "next", "keep", "file"):
        note.add_argument(
            "--" + flag, action="append", default=[], help="Repeat for multiple items"
        )
    note.add_argument(
        "--clear", action="store_true", help="Remove only the current handoff"
    )
    commands.add_parser(
        "enable", help="Add a reversible usage hint to this checkout's AGENTS.md"
    )
    commands.add_parser("disable", help="Remove the unchanged usage hint")
    commands.add_parser(
        "clean", help="Delete this project's saved raw logs, leaving counters and note"
    )
    return p


def main():
    # Match the UTF-8 previews written by capture() even on ASCII-only runners.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        try:
            return _dispatch()
        finally:
            # Detect a closed downstream pipe here, before interpreter shutdown.
            sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "wb") as null:
            os.dup2(null.fileno(), sys.stdout.fileno())
        return 1
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as err:
        print("codex-sift:", err, file=sys.stderr)
        return 2


def _dispatch():
    p = parser()
    if len(sys.argv) == 1:
        p.print_help()
        return 0
    a = p.parse_args()
    if a.action in ("run", "filter", "show") and not 512 <= a.limit <= 65536:
        p.error("--limit must be between 512 and 65536 bytes")
    if a.action == "show":
        if a.find == "":
            p.error("--find needs a search term")
        if a.lines == "":
            p.error("--lines needs a line number or range, e.g. --lines 12:20")
    if a.action == "demo":
        from .demo import demo, hud_demo

        if a.hud is not None:
            hud_demo(a.hud)
        else:
            demo()
        return 0
    if a.action in ("run", "filter"):
        argv = []
        if a.action == "run":
            argv = a.argv[1:] if a.argv[:1] == ["--"] else a.argv
            if not argv:
                p.error(
                    f"Missing command. Try: {executable()} run -- python3 -m unittest -v"
                )
        return capture(
            None if a.no_store else Store(),
            argv,
            a.limit,
            no_store=a.no_store,
            as_json=a.json,
        )
    if a.action == "preview":
        from .recommend import preview

        data = preview(sys.stdin.buffer.read(8192).decode("utf-8", "ignore"))
        rec = data["recommendation"]
        print(
            json.dumps(data)
            if a.json
            else " · ".join(
                filter(
                    None,
                    (
                        data["task"],
                        data["complexity"] if data["task"] else None,
                        rec.get("setting"),
                        rec["why"],
                    ),
                )
            )
        )
        return 0
    store = Store(exact_root=getattr(a, "project_root", None))
    if a.action == "history":
        if a.limit < 0:
            p.error("--limit must be nonnegative")
        data = history(store, a.session, a.task)
        print(json.dumps(data) if a.json else describe(data, a.limit))
        return 0
    if a.action == "label":
        print(json.dumps(save_label(store, a.id, a.task, a.outcome)))
        return 0
    if a.action == "watch":
        from .live import watch

        return watch(store, a)
    if a.action == "show":
        show(store, a.id, a.lines, a.find, a.raw, a.limit, context=a.context)
    elif a.action == "handoff":
        if a.clear and any((a.goal, a.done, a.next, a.keep, a.file)):
            p.error("Use --clear by itself")
        print(checkpoint(store, a))
        if (a.goal or a.clear) and store.report.exists():
            from .report import make_report

            make_report(store, snapshot(store))
    elif a.action in ("enable", "disable"):
        print(configure(store.root, a.action == "enable"))
    elif a.action == "clean":
        print(f"Removed {store.clean(all_logs=True)} local logs")
    elif a.action == "status":
        data = snapshot(store, a.session)
        print(json.dumps(data) if a.json else status(data))
    elif a.action == "report":
        from .report import make_report

        print(make_report(store, snapshot(store, a.session), a.open, session=a.session))
    return 0
