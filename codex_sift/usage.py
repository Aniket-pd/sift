"""Read local Codex counters. Never copy prompts, tool arguments or responses into a report."""

import json
import os
import re
from collections import deque
from datetime import datetime
from pathlib import Path


def ratio(num, den):
    return 100 * num / den if den else 0


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()


def belongs(path, root):
    try:
        with path.open("rb") as f:
            row = json.loads(f.readline(4 * 1024 * 1024))
        if row.get("type") != "session_meta":
            return False
        meta = row["payload"]
        if isinstance(meta.get("source"), dict) and "subagent" in meta["source"]:
            return False
        cwd = Path(meta["cwd"])
        return cwd.is_absolute() and cwd.resolve().is_relative_to(root)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
        return False


def locate(root, session=None, directory=None):
    root = Path(root).resolve()
    logs = directory if directory is not None else codex_home() / "sessions"
    explicit = bool(session)
    session = session or os.environ.get("CODEX_THREAD_ID")
    if session and not re.fullmatch(r"[0-9A-Fa-f-]{6,48}", session):
        if explicit:
            raise ValueError(
                "Use a thread ID or at least six characters of its prefix."
            )
        session = None
    if not logs.is_dir():
        if explicit:
            raise ValueError(
                "No Codex sessions found. Check CODEX_HOME and the session ID."
            )
        return None
    # Search this checkout only. The time prefix of rollout filenames is 19 characters.
    paths = []
    for path in logs.glob("*/*/*/rollout-*.jsonl"):
        if path.is_symlink():
            continue
        try:
            paths.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue
    paths.sort(reverse=True)
    if session:
        matches = [
            path
            for _, path in paths
            if path.stem[28:].lower().startswith(session.lower())
            and belongs(path, root)
        ]
        if len(matches) == 1:
            return matches[0]
        if explicit:
            raise ValueError("Select exactly one session in this checkout.")
    return next((path for _, path in paths if belongs(path, root)), None)


def counters(item):
    if not isinstance(item, dict):
        return None
    numbers = [
        item.get(k, 0) for k in ("input_tokens", "cached_input_tokens", "output_tokens")
    ]
    if any(type(n) is not int or n < 0 for n in numbers):
        return None
    if numbers[1] > numbers[0] or not any(numbers):
        return None
    return tuple(numbers)


def analyze(path):
    """Use exactly one format for each session, preferring per-response records."""
    if not path:
        return None
    modern, legacy, seen = [], [], set()
    cumulative = None
    window = 0
    turn = 0
    stamp = None
    with path.open("rb") as f:
        for raw in f:
            if not any(
                key in raw[:256]
                for key in (b"token_usage_record", b"token_count", b"turn_context")
            ):
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue  # the active thread may end with a partial write
            if not isinstance(row, dict) or not isinstance(row.get("payload"), dict):
                continue
            payload = row["payload"]
            if row.get("type") == "turn_context":
                turn += 1
            if row.get("type") == "token_usage_record":
                response = payload.get("response_id")
                counts = counters(payload.get("usage"))
                if not counts or (isinstance(response, str) and response in seen):
                    continue
                if isinstance(response, str) and response:
                    seen.add(response)
                modern.append((turn, counts))
            elif (
                row.get("type") == "event_msg" and payload.get("type") == "token_count"
            ):
                info = payload.get("info")
                if not isinstance(info, dict):
                    continue
                value = info.get("model_context_window")
                if type(value) is int and value > 0:
                    window = value
                total = counters(info.get("total_token_usage"))
                last = counters(info.get("last_token_usage"))
                if total:
                    if total == cumulative:
                        continue
                    if cumulative is not None:
                        delta = tuple(a - b for a, b in zip(total, cumulative))
                        last = (
                            delta if min(delta) >= 0 and delta[1] <= delta[0] else last
                        )
                    cumulative = total
                if last:
                    legacy.append((turn, last))
                elif total and not legacy:
                    legacy.append((turn, total))
            else:
                continue
            if isinstance(row.get("timestamp"), str):
                stamp = row["timestamp"]
    records = modern or legacy
    if not records:
        return None
    inputs, cached, outputs = [sum(v) for v in zip(*(counts for _, counts in records))]
    last_in = records[-1][1][0]
    recent = records[-10:]
    recent_in = sum(t[1][0] for t in recent)
    recent_cached = sum(t[1][1] for t in recent)
    largest = max(
        range(len(records)), key=lambda i: records[i][1][0] - records[i][1][1]
    )
    try:
        stamp = (
            datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            .astimezone()
            .isoformat(timespec="minutes")
        )
    except (ValueError, TypeError, AttributeError, OverflowError):
        stamp = None
    return {
        "requests": len(records),
        "turns": len({n for n, _ in records}),
        "input": inputs,
        "cached": cached,
        "fresh": inputs - cached,
        "output": outputs,
        "last_input": last_in,
        "last_cached": records[-1][1][1],
        "recent_count": len(recent),
        "recent_input": recent_in,
        "recent_cached": recent_cached,
        "window": window,
        "cache_pct": round(ratio(recent_cached, recent_in), 2),
        "at": stamp,
        "series": [list(counts) for _, counts in records],
        "largest": largest,
        "source": "per-response" if modern else "legacy",
    }


def stats(store):
    recent = deque(maxlen=8)
    raw = sent = checks = shortened = 0
    for row in store.rows():
        checks += 1
        raw += row["raw"]
        sent += row["sent"]
        shortened += row["sent"] < row["raw"]
        recent.append(row)
    return {
        "raw": raw,
        "sent": sent,
        "avoided": raw - sent,
        "percent": round(ratio(raw - sent, raw), 2),
        "checks": checks,
        "shortened": shortened,
        "recent": [
            {k: r.get(k) for k in ("at", "raw", "sent", "id", "status")}
            for r in reversed(recent)
        ],
    }


def snapshot(store, session=None):
    selected = locate(store.root, session)
    usage = analyze(selected)
    return {
        "usage": usage,
        "logs": stats(store),
        "handoff": store.note.is_file(),
        "selection": "selected"
        if session
        else (
            "current"
            if selected
            and os.environ.get("CODEX_THREAD_ID")
            and selected.stem.endswith(os.environ["CODEX_THREAD_ID"])
            else "latest"
        ),
    }


def status(data):
    usage, logs = data["usage"], data["logs"]
    lines = []
    if usage:
        window = f" of {usage['window']:,} window" if usage["window"] else ""
        lines.append(
            f"Codex · {data['selection']} thread · {usage['requests']} calls · {usage['turns']} turns"
        )
        lines.append(
            f"Latest input {usage['last_input']:,}{window} · {usage['cache_pct']:.1f}% cached over last {usage['recent_count']} calls"
        )
        lines.append(
            f"Thread totals · {usage['fresh']:,} fresh + {usage['cached']:,} cached input · {usage['output']:,} output"
        )
    else:
        lines.append(
            "No readable Codex counters for this checkout. Log filtering still works."
        )
    lines.append(
        f"Sift · {logs['shortened']}/{logs['checks']} outputs shortened · {logs['avoided']:,} bytes kept out ({logs['percent']:.1f}%)"
    )
    if data["handoff"]:
        from .project import executable

        lines.append(
            f"A project handoff is ready. Review it with {executable()} handoff."
        )
    return "\n".join(lines)
