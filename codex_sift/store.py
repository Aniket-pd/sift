"""Per-user, per-checkout storage. No command arguments or session text in the ledger."""

import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

if os.name == "posix":
    import fcntl


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def project_root(path=None):
    here = Path(path or Path.cwd()).resolve()
    for directory in [here, *here.parents]:
        if (directory / ".git").exists():
            return directory
    return here


def private_dir(path):
    if path.is_symlink():
        raise ValueError("Refusing to store private state in a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if hasattr(os, "getuid") and path.stat().st_uid != os.getuid():
        raise ValueError("Private store belongs to another user")
    path.chmod(0o700)
    return path


def atomic_write(path, data, mode=0o600):
    """Publish only a complete file. The staging file is never world-readable."""
    fd, tmp = tempfile.mkstemp(prefix=".sift-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


class Store:
    def __init__(self, root=None, base=None, *, exact_root=None):
        # The GUI already knows the checkout. Canonicalize aliases like /tmp on
        # macOS so the CLI, ratings and watcher share the same project key.
        self.root = (
            Path(exact_root).expanduser().resolve()
            if exact_root
            else project_root(root)
        )
        key = hashlib.sha256(os.fsencode(str(self.root))).hexdigest()[:20]
        if base is None:
            xdg = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
            base = xdg / "codex-sift"
        self.base = private_dir(Path(base).expanduser().absolute())
        self.path = private_dir(self.base / key)
        self.ledger = self.path / "runs.jsonl"
        self.note = self.path / "handoff.md"
        self.report = self.path / "report.html"

    def identifier(self):
        return secrets.token_hex(6)

    def raw(self, key):
        if not re.fullmatch("[0-9a-f]{12}", key):
            raise ValueError("Use a 12-character log ID from this project")
        path = self.path / (key + ".log")
        if path.is_symlink():
            raise ValueError("Invalid log path")
        return path

    @contextmanager
    def capture_file(self):
        """Keep active captures distinguishable from an interrupted process."""
        while True:
            with tempfile.NamedTemporaryFile(
                dir=self.path, prefix=".run-v2-", delete=False
            ) as spool:
                path = Path(spool.name)
                try:
                    if os.name == "posix":
                        fcntl.flock(spool, fcntl.LOCK_EX)
                        # A concurrent cleanup may have won the race immediately
                        # after creation. Retry before starting the command.
                        if not path.exists():
                            continue
                    yield spool
                    return
                finally:
                    if os.name != "posix":
                        spool.close()
                    path.unlink(missing_ok=True)

    def _clean_interrupted(self, ttl):
        removed = 0
        for path in self.path.glob(".run-*"):
            if not re.fullmatch(r"\.run-(?:v2-)?[a-z0-9_]{8}", path.name):
                continue
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                # Legacy builds lack advisory locks. Leave fresh files alone.
                if os.name != "posix" or not path.name.startswith(".run-v2-"):
                    if time.time() - info.st_mtime <= ttl:
                        continue
                    path.unlink()
                else:
                    with path.open("rb") as spool:
                        fcntl.flock(spool, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        path.unlink()
                removed += 1
            except (FileNotFoundError, BlockingIOError, PermissionError):
                # Active capture, concurrent cleanup, or already published.
                continue
        return removed

    def clean(self, all_logs=False, ttl=86400, cap=64 * 1024 * 1024):
        size = count = 0
        removed = self._clean_interrupted(ttl)
        logs = []
        for path in self.path.glob("*.log"):
            if not re.fullmatch("[0-9a-f]{12}", path.stem) or path.is_symlink():
                continue
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            logs.append((info.st_mtime, path, info.st_size))
        for mtime, path, length in sorted(logs, reverse=True):
            expired = time.time() - mtime > ttl
            if all_logs or expired or (count and size + length > cap) or count >= 50:
                path.unlink(missing_ok=True)
                removed += 1
            else:
                size += length
                count += 1
        return removed

    def record(self, row):
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.ledger, flags, 0o600)
        try:
            os.write(fd, (json.dumps(row, separators=(",", ":")) + "\n").encode())
        finally:
            os.close(fd)

    @staticmethod
    def _row(line):
        try:
            item = json.loads(line)
            if (
                isinstance(item, dict)
                and type(item.get("raw")) is int
                and type(item.get("sent")) is int
                and 0 <= item["sent"] <= item["raw"]
            ):
                return item
        except (ValueError, RecursionError):
            pass
        return None

    def latest_for_command(self, command_hash):
        """Bound repeat detection independently of the lifetime statistics."""
        if not self.ledger.is_file() or self.ledger.is_symlink():
            return None
        needle = command_hash.encode("ascii")
        with self.ledger.open("rb") as file:
            size = file.seek(0, os.SEEK_END)
            offset = max(0, size - 256 * 1024)
            file.seek(offset)
            lines = file.read(size - offset).splitlines()
        if offset and lines:
            # The initial fragment need not begin at a record boundary.
            lines.pop(0)
        for line in reversed(lines):
            if needle in line:
                item = self._row(line)
                if item and item.get("command") == command_hash:
                    return item
        return None

    def rows(self):
        if not self.ledger.exists() or self.ledger.is_symlink():
            return
        with self.ledger.open("rb") as file:
            for line in file:
                item = self._row(line)
                if item is not None:
                    yield item
