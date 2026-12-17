"""Explicit, reversible project integration. No global Codex settings or hooks."""

import os
import shlex
import shutil
import stat
import sys
from datetime import date
from pathlib import Path

from .store import atomic_write

START = "<!-- codex-sift:start -->"
END = "<!-- codex-sift:end -->"
DEFAULT_PATH = Path.home() / ".local/bin/codex-sift"


def _installed():
    if shutil.which("codex-sift"):
        return "codex-sift"
    if DEFAULT_PATH.is_file() and os.access(DEFAULT_PATH, os.X_OK):
        return "~/.local/bin/codex-sift"
    return None


def executable():
    """Give a runnable example even before the user installs a PATH entry."""
    entry = Path(sys.argv[0]).resolve()
    if entry == DEFAULT_PATH.resolve() or entry.parts[-3:] == (
        "Contents",
        "Resources",
        "codex-sift",
    ):
        return _installed() or "codex-sift"
    if entry.name == "__main__.py" and entry.parent.name == "codex_sift":
        return "python3 -m codex_sift"
    # Only suggest our own launcher, never the calling test runner or library host.
    if entry.is_file() and (
        entry == Path(__file__).resolve().parents[1] / "sift"
        or getattr(__spec__.loader, "archive", None)
        or entry.name == "codex-sift"
    ):
        found = shutil.which("codex-sift")
        if found and Path(found).resolve() == entry:
            return "codex-sift"
        if not str(entry).isprintable():
            return _installed() or "codex-sift"
        try:
            arg = shlex.quote("./" + str(entry.relative_to(Path.cwd())))
        except ValueError:
            if entry.is_relative_to(Path.home()):
                arg = "~/" + shlex.quote(str(entry.relative_to(Path.home())))
            else:
                arg = shlex.quote(str(entry))
        return "python3 " + arg
    return _installed() or "codex-sift"


def rule(cmd):
    return (
        f"\n\n{START}\n"
        f"If installed, use `{cmd} run -- <command>` for noisy noninteractive builds/tests. "
        "Check exit status and retrieve missing lines by ID. "
        "For requested handoffs use its `handoff` command. Omit secrets.\n"
        f"{END}\n"
    )


def configure(root, enable, cmd=None):
    path = root / "AGENTS.md"
    if path.is_symlink():
        raise ValueError("Will not edit a symlinked instruction file")
    original = path.read_bytes() if path.exists() else b""
    body = original.decode("utf8")
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    if START in body or END in body:
        if body.count(START) != 1 or body.count(END) != 1:
            raise ValueError("Review the existing codex-sift block manually")
        found = next(
            (
                rule(name)
                for name in ("codex-sift", "~/.local/bin/codex-sift")
                if rule(name) in body
            ),
            None,
        )
        if not found:
            raise ValueError(
                "The managed block was customized. Review it before replacing it."
            )
        if enable:
            return "Project instructions already enabled"
        changed = body.replace(found, "", 1)
        if changed:
            atomic_write(path, changed.encode(), mode)
        else:
            # The managed block was the only content. Leave an empty user file alone.
            atomic_write(path, b"", mode)
        return "Removed the codex-sift block from AGENTS.md"
    if not enable:
        return "No project instruction block to remove"
    # Never put a machine-specific checkout or temporary zipapp path in Git.
    name = cmd or _installed()
    if not name:
        raise ValueError(
            "Install codex-sift in ~/.local/bin or PATH before enabling instructions"
        )
    atomic_write(path, original + rule(name).encode(), mode)
    return "Added a short project rule to AGENTS.md. New Codex chats can read it."


def checkpoint(store, args):
    """Save only explicitly supplied text. Never generate a note from transcript contents."""
    if args.clear:
        store.note.unlink(missing_ok=True)
        return "Project handoff cleared"
    if store.note.is_symlink():
        raise ValueError("Invalid handoff location")
    if not any((args.goal, args.done, args.next, args.keep, args.file)):
        if not store.note.exists():
            raise ValueError("No handoff. Save one with handoff --goal ... --next ...")
        return store.note.read_text(encoding="utf8").rstrip()
    if not (args.goal or "").strip() or not any(x.strip() for x in (args.next or [])):
        raise ValueError("Provide both --goal and --next to save a handoff")
    sections = [f"Project handoff · {date.today().isoformat()}", "", args.goal.strip()]
    for label, values in (
        ("Completed", args.done),
        ("Constraints", args.keep),
        ("Relevant files", args.file),
        ("Next", args.next),
    ):
        if values:
            sections.extend(["", label, *["- " + value.strip() for value in values]])
    data = ("\n".join(sections) + "\n").encode()
    if len(data) > 4096:
        raise ValueError(
            "Shorten the handoff to 4,096 UTF-8 bytes. Link to longer project files."
        )
    atomic_write(store.note, data)
    return f"Saved {len(data):,} bytes locally. Ask a new project chat to run `{executable()} handoff`."


def read_note(store):
    if store.note.is_file() and not store.note.is_symlink():
        return store.note.read_text(encoding="utf8")[:4096]
    return ""
