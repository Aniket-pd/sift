"""Bounded model-facing views of complete local command output."""

import hashlib
import heapq
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque

from .project import executable
from .store import now

ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
FAIL = re.compile(
    r"\b(?:fatal|panic(?:ked)?|exception|assertionerror|traceback|fail(?:ed|ure|ures)?|"
    r"command not found|no such file or directory|permission denied|npm err|"
    r"errors?|unhandled|rejected|mismatch|not ok)\b|\b\w{1,100}(?:Error|Exception):"
    r"|^E\s{2,}|^F{2,}|[✗✖❌]",
    re.IGNORECASE,
)
LOCATION = re.compile(r"(?:\.\w{1,10}(?:[:(]\d+|[\"'], line \d+)|^\s*-->)")
DETAIL = re.compile(
    r"\b(expected|actual|received|got|cause[d]? by|assert|help|diff)\b",
    re.IGNORECASE,
)
SUMMARY = re.compile(
    r"\b(?:ran \d+ tests?|test suites?|tests? result|passed|skipped|exit code|finished|duration|warning)\b",
    re.IGNORECASE,
)
PASS = re.compile(r"^(?:PASS(?:ED)?\b|ok\b|[✔✓])", re.IGNORECASE)
RUNNER_PASS = re.compile(
    r"^(?:test\w*(?: \(\S+\))? \.\.\. ok$|Test Case .* passed \([^)]*\)\.?$|"
    r"--- PASS: \S+(?: \(\d+(?:\.\d+)?s\))?$)",
    re.IGNORECASE,
)
PYTEST_PASS = re.compile(r"PASSED(?:\s+\[[^\]]*\])?", re.IGNORECASE)
COUNTER = re.compile(r"\b\d+\b")
MAX_LINE = 128 * 1024
LIMIT = 2400
# Preserve runner totals and named failures even when captured logs contain
# thousands of higher-scoring "error" lines. Match shapes, never run commands.
TOTAL = re.compile(
    r"^(?:=+\s*)?(?:\d+ (?:failed|passed|errors?|skipped|xfailed|xpassed)\b"
    r"|Tests?:?\s+\d+ (?:passed|failed|skipped)|test result: (?:ok|FAILED)\."
    r"|Executed \d+ tests?,? with \d+ failures?|Ran \d+ tests? in "
    r"|OK(?: \(.+\))?$|FAILED \((?:failures|errors)=|# (?:pass|fail|skipped) \d+$)",
    re.IGNORECASE,
)
NAMED_FAILURE = re.compile(
    r"^(?:FAILED \S+::|ERROR \S+::|ERROR: test\w*|FAIL(?:ED)?: |--- FAIL: |FAIL\s+\S+"
    r"|not ok \d+|Test Case .+ failed \(|test \S+ \.\.\. FAILED|[✗✖✘❌]|●\s+\S)"
)
CAPTURE = re.compile(r"^-{3,} Captured (?:stdout|stderr|log)\b")
SECTION = re.compile(r"^(?:={3,}|_{3,})\s+\S")


def lines(stream):
    """Read a file once. Bound memory even if a tool emits a giant JSON line."""
    n = 0
    while True:
        chunk = stream.readline(MAX_LINE + 1)
        if not chunk:
            return
        n += 1
        if len(chunk) > MAX_LINE and not chunk.endswith(b"\n"):
            # A final short read can straddle the diagnostic. Keep a rolling
            # window across reads, including when the last byte isn't a newline.
            half = MAX_LINE // 2
            tail = chunk[-half:]
            while part := stream.readline(MAX_LINE):
                tail = (tail + part)[-half:]
                if part.endswith(b"\n"):
                    break
            chunk = chunk[:half] + b" ... [long line] ... " + tail
        text = chunk.decode("utf-8", "replace").rstrip("\r\n")
        if not text.isprintable():
            text = CONTROL.sub("", ANSI.sub("", text))
        yield n, text


def crop(text, size, anchor=None):
    data = text.encode()
    if len(data) <= size:
        return text
    if size < 12:
        return data[:size].decode("utf8", "ignore")
    start = 0
    if anchor:
        pos = len(text[:anchor].encode())
        start = min(max(0, pos - size // 3), len(data) - size + 6)
    if start:
        return "…" + data[start : start + size - 6].decode("utf8", "ignore") + "…"
    return data[: size - 3].decode("utf8", "ignore") + "…"


def priority(text):
    failure = FAIL.search(text)
    if failure:
        if (
            LOCATION.search(text)
            or "Error:" in text
            or text.startswith(("FAIL:", "FAIL ", "FAILED "))
        ):
            return 100, failure.start()
        return 90, failure.start()
    if LOCATION.search(text):
        return (103 if DETAIL.search(text) else 74), None
    if DETAIL.search(text):
        return 70, None
    if SUMMARY.search(text):
        return 64, None
    return 0, None


def runner_pass(line):
    if "::test" in line:
        case, _, result = line.partition(" ")
        if "::test" in case and PYTEST_PASS.fullmatch(result):
            return True
    return RUNNER_PASS.match(line)


def summarize(stream, budget):
    """Prefer distinct errors with surrounding lines, then summaries and stream edges."""
    previous = None
    pool = {}
    highlights = {}
    totals = deque(maxlen=4)
    recent = deque(maxlen=16)
    captured = False
    capture_edges = {}
    tail = deque(maxlen=6)
    adjacent = 0
    passes = n = 0
    limit = max(32, min(512, budget // 20))
    width = min(640, max(100, budget // 4))
    for n, text in lines(stream):
        stripped = text.strip()
        if not stripped:
            continue
        # Well-formed passing test lines dominate verbose builds. Avoid a full
        # diagnostic scan for those, but still inspect ambiguous PASS prefixes.
        if not captured and runner_pass(stripped):
            passes += 1
            previous = (n, crop(text, width))
            adjacent = 0
            continue
        is_total = TOTAL.match(stripped)
        if CAPTURE.match(stripped):
            captured = True
        elif SECTION.match(stripped) or is_total:
            captured = False
        elif captured:
            # Keep bounded evidence for truncated runs, without filling spare
            # space with captured application logs. Full output stays retrievable.
            value = crop(text, min(180, max(80, budget // 5)))
            capture_edges.setdefault("first", (n, value))
            capture_edges["last"] = (n, value)
            continue
        score, anchor = priority(text)
        passed = score < 70 and PASS.match(stripped) and stripped.upper() != "OK"
        if passed:
            passes += 1
        value = crop(text, width, anchor)
        if is_total and not captured:
            totals.append((n, value))
        elif not captured:
            # Reserve separate slots so one noisy block cannot evict the
            # short failure list or the first actionable assertion.
            if NAMED_FAILURE.match(stripped):
                highlights.setdefault("name", (n, value))
                highlights["last"] = (n, value)
                score = 108
            if stripped.startswith(("E   ", "AssertionError:", "panicked at ")):
                highlights.setdefault("assertion", (n, value))
                score = 109
        # Changing counters or line numbers should not fill the preview with
        # one recurring error. Keep the original text and promote distinct
        # diagnostics first. Never demote named failures or assertions.
        if 64 <= score <= 100 and not passed:
            pattern = COUNTER.sub("#", value)
            if recent.count(pattern) >= 2:
                score = 36
            recent.append(pattern)
        if not passed:
            tail.append((n, value))
        if score >= 90 and previous:
            pool[previous[0]] = max(pool.get(previous[0], (0, "")), (48, previous[1]))
        rank = 0 if passed else max(score, adjacent, 24 if n <= 2 else 0)
        if rank:
            pool[n] = (rank, value)
        adjacent = 60 if score >= 90 else max(0, adjacent - 30)
        previous = (n, value)
        if len(pool) > limit * 3:
            # Keep both ends of runs with many equally ranked diagnostics.
            top = heapq.nlargest(limit, pool, key=lambda i: (pool[i][0], -i))
            pool = {i: pool[i] for i in set(top) | set(sorted(pool)[-limit:])}
    for i, text in tail:
        rank = 83 if i == tail[-1][0] else 40
        pool[i] = max((rank, text), pool.get(i, (0, "")))
    if not pool and previous:
        pool[previous[0]] = (20, previous[1])
    for i, value in capture_edges.values():
        pool[i] = (20, value)
    for key, (i, value) in highlights.items():
        pool[i] = ({"name": 115, "assertion": 114, "last": 113}[key], value)
    for rank, (i, value) in enumerate(reversed(totals)):
        pool[i] = (120 - rank, value)
    chosen = {}
    seen = set()
    remaining = budget
    for i in sorted(pool, key=lambda i: (-pool[i][0], i)):
        score, line = pool[i]
        if line in seen:
            continue
        item = f"{i}│ {line}\n"
        length = len(item.encode())
        if length > remaining:
            continue
        chosen[i] = item
        seen.add(line)
        remaining -= length
    return "".join(chosen[i] for i in sorted(chosen)), n, passes


def last_status(store, command_hash, digest):
    if not command_hash:
        return ""
    last = store.latest_for_command(command_hash)
    if last and last.get("digest") == digest:
        return " · identical log"
    return ""


def compact(store, stream, size, key, status, command_hash, limit):
    stream.seek(0)
    if size <= min(limit, 700):
        return stream.read(), None
    fingerprint = None
    repeat = ""
    if key is None:
        footer = "[no log saved · omitted output cannot be recovered]\n"
    else:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(131072), b""):
            digest.update(block)
        fingerprint = digest.hexdigest()
        repeat = last_status(store, command_hash, fingerprint)
        stream.seek(0)
        command = executable()
        if len(command.encode()) > 120:
            command = "use this CLI:"
        footer = f"[more: {command} show {key} --lines 1:30 · --find TEXT · --raw for full log]\n"
    label = f"exit {status}" if status is not None else "stdin"
    # All counts are bounded by the input length. Reserve header + receipt in
    # bytes before choosing lines, including when the executable path is long.
    reserve = f"[sift {label} · partial · {size}/{size} lines cropped · {size} pass lines{repeat}]\n"
    body, count, passes = summarize(stream, limit - len((reserve + footer).encode()))
    stats = f" · {passes} pass line{'s' if passes != 1 else ''}" if passes else ""
    shown = body.count("\n")
    coverage = f"{shown}/{count} lines"
    if shown == count:
        coverage = f"{shown} line{'s' if shown != 1 else ''} cropped"
    heading = f"[sift {label} · partial · {coverage}{stats}{repeat}]\n"
    data = (heading + body + footer).encode()
    if len(data) >= size or (size <= limit and (passes < 5 or len(data) > size * 0.75)):
        stream.seek(0)
        return stream.read(), None
    return data, fingerprint


def write_json(output, status, data, size, partial=False, key=None):
    """Byte counts describe the original stream and the pre-decode text view."""
    result = {
        "exit": status,
        "preview": data.decode("utf-8", "replace"),
        "partial": partial,
        "id": key if partial else None,
        "raw_bytes": size,
        "preview_bytes": len(data),
    }
    output.write((json.dumps(result) + "\n").encode())
    output.flush()


def capture(
    store, argv, limit, stdin=None, stdout=None, *, no_store=False, as_json=False
):
    """Run a noninteractive child or filter stdin. No shell or implicit command rerun."""
    output = sys.stdout.buffer if stdout is None else stdout
    command_hash = None
    status = None
    start = time.monotonic()
    if no_store:
        key = None
    else:
        store.clean()
        key = store.identifier()
    with tempfile.TemporaryFile() if no_store else store.capture_file() as spool:
        if argv:
            if not no_store:
                command_hash = hashlib.sha256(
                    b"\0".join(os.fsencode(s) for s in [os.getcwd(), *argv])
                ).hexdigest()
            try:
                status = subprocess.run(
                    argv, stdout=spool, stderr=subprocess.STDOUT, check=False
                ).returncode
                if status < 0:
                    status = 128 - status
            except OSError as exc:
                missing = isinstance(exc, FileNotFoundError)
                status = 127 if missing else 126
                reason = "not found" if missing else "is not runnable"
                message = f"codex-sift: executable {reason}"
                if as_json:
                    write_json(output, status, (message + "\n").encode(), 0)
                else:
                    print(message, file=sys.stderr)
                return status
        else:
            shutil.copyfileobj(stdin or sys.stdin.buffer, spool)
        spool.flush()
        size = os.fstat(spool.fileno()).st_size
        data, fingerprint = compact(
            store, spool, size, key, status, command_hash, limit
        )
        if fingerprint is not None:
            if os.name != "posix":
                spool.close()
            os.replace(spool.name, store.raw(key))
    if not no_store:
        store.record(
            {
                "at": now(),
                "id": key,
                "raw": size,
                "sent": len(data),
                "status": status,
                "command": command_hash,
                "digest": fingerprint,
                "seconds": round(time.monotonic() - start, 3),
            }
        )
    if as_json:
        write_json(output, status, data, size, len(data) < size, key)
    else:
        output.write(data)
        output.flush()
    return 0 if status is None else status


def show(store, key, span, find, raw, limit, *, context=None):
    if context is not None:
        if find is None:
            raise ValueError("--context requires --find")
        if not 0 <= context <= 20:
            raise ValueError("--context must be between 0 and 20 lines")
    context = context or 0
    store.clean()
    path = store.raw(key)
    if not path.is_file():
        raise ValueError(
            "No saved log for that ID here. Check the project or retention period."
        )
    with path.open("rb") as file:
        if raw:
            shutil.copyfileobj(file, sys.stdout.buffer)
            return
        lo, hi = 1, 30
        if span:
            match = re.fullmatch(r"([1-9]\d*)(?::([1-9]\d*))?", span)
            if not match:
                raise ValueError("Use --lines FIRST:LAST or --lines NUMBER")
            lo, hi = int(match[1]), int(match[2] or match[1])
            if hi < lo:
                raise ValueError("Reversed line range")
        left = limit - 80
        matched = False
        query = find.casefold() if find is not None else None
        # Queue only lines not yet displayed. Overlapping windows thus share
        # their context, even when several consecutive lines match.
        before = deque(maxlen=context)
        through = 0
        width = max(32, min(512, left // (2 * context + 2) - 16))
        shortened = False
        for i, line in lines(file):
            if find is not None:
                folded = line.casefold()
                match_at = folded.find(query)
                if match_at < 0:
                    if i > through:
                        if context:
                            before.append(f"  {i}│ {crop(line, width)}\n")
                        continue
                    match_at = None
                # Case folding may expand one character to several (ß → ss).
                elif len(folded) != len(line):
                    offset = 0
                    for j, char in enumerate(line):
                        offset += len(char.casefold())
                        if offset > match_at:
                            match_at = j
                            break
            elif i > hi:
                break
            elif i < lo:
                continue
            else:
                match_at = 0
            matched = True
            if left < 60:
                print(f"… more at line {i} · use --lines or --raw")
                return
            marker = ""
            if context:
                if match_at is not None:
                    through = i + context
                    # Keep the nearest context first. Reserve space for the hit
                    # itself even if it follows many unusually long lines.
                    space = left // 3
                    pending = []
                    for row in reversed(before):
                        length = len(row.encode())
                        if length > space:
                            shortened = True
                            break
                        pending.append(row)
                        space -= length
                        left -= length
                    print("".join(reversed(pending)), end="")
                    before.clear()
                marker = "> " if match_at is not None else "  "
            room = left - 24
            if context:
                room = min(room, width if match_at is None else (limit - 80) // 2)
            data = f"{marker}{i}│ {crop(line, room, match_at)}\n"
            print(data, end="")
            left -= len(data.encode())
        if not matched:
            print("No matching lines in the preview. Use --raw for exact bytes.")
        elif shortened:
            print("… context shortened · increase --limit for more")
