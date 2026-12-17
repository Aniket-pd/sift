"""Read-only reconstruction of model usage. Only explicit user ratings are persisted."""

import json
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median

from .activity import Activity, consume, fingerprint, turn_key
from .store import atomic_write, private_dir
from .tasks import TASKS, display_task
from .usage import belongs, codex_home, locate

OUTCOMES = ("solved", "partial", "failed")


def label_for(store, key):
    path = store.path / "ratings" / (key + ".json")
    if path.is_symlink() or path.parent.is_symlink():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        k: raw[k]
        for k, options in (("task", TASKS), ("outcome", OUTCOMES))
        if raw.get(k) in options
    }


def save_label(store, key, task=None, outcome=None):
    if task is None and outcome is None:
        raise ValueError("Provide --task or --outcome.")
    match = next((row for row in history(store)["turns"] if row["id"] == key), None)
    if not match:
        raise ValueError("Use the exact turn ID from this project's history.")
    if match["phase"] == "unfinished" and outcome in OUTCOMES:
        raise ValueError("Wait for the turn to finish before rating it.")
    tag = label_for(store, key)
    for name, value, choices in (("task", task, TASKS), ("outcome", outcome, OUTCOMES)):
        if value == "clear":
            tag.pop(name, None)
        elif value is not None:
            if value not in choices:
                raise ValueError("Invalid label")
            tag[name] = value
    path = private_dir(store.path / "ratings") / (key + ".json")
    if tag:
        atomic_write(path, json.dumps(tag).encode())
    else:
        path.unlink(missing_ok=True)
    return tag


def stamp(row):
    try:
        dt = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except (KeyError, ValueError, AttributeError, OverflowError, OSError):
        return None


def observed(a):
    if a.edited:
        return "edit"
    if a.last_check != "No check seen":
        return "check"
    if a.reads:
        return "read"
    return "tools" if a.tools or a.wrappers or a.legacy_ends else "no tools"


def tracker(path, store):
    return Activity((lambda a: label_for(store, turn_key(path, a))) if store else None)


def read_thread(path, store=None):
    """Keep only aggregates. Drop the initial legacy stream if response records exist."""
    a = tracker(path, store)
    rows = []
    start = None

    def finish():
        if not a.calls:
            return
        m = a.metrics()
        first = a.records[-a.calls]
        row = {
            k: m[k]
            for k in (
                "task",
                "task_source",
                "task_reason",
                "task_confidence",
                "complexity",
                "blocker",
                "outcome",
                "model",
                "effort",
                "calls",
                "fresh",
                "cached",
                "output",
                "tools",
                "rereads",
                "retries",
                "progress",
                "tests",
            )
        }
        row.update(
            id=turn_key(path, a),
            at=start,
            turn=a.turns,
            phase=a.phase,
            observed=observed(a),
            first_input=first[0],
            first_cached=first[1],
            modern=a.modern,
        )
        rows.append(row)

    def before(row):
        nonlocal start
        if a.begins_turn(row):
            finish()
            start = stamp(row)
        elif not start:
            start = stamp(row)

    with path.open("rb") as stream:
        consume(stream, a, before=before)
    finish()
    return [row for row in rows if row.pop("modern") == a.modern]


def change(previous, current):
    if (
        previous is None
        or previous["turn"] + 1 != current["turn"]
        or not current["first_input"]
    ):
        return None
    for k in ("model", "effort"):
        if any(r[k] in ("unknown", "mixed") for r in (previous, current)):
            return None
        if previous[k] != current[k]:
            return k
    return "same"


def summarize(rows):
    models = defaultdict(list)
    switches = defaultdict(list)
    for r in rows:
        if r["phase"] == "completed":
            models[r["model"], r["effort"]].append(r)
        if r["change"]:
            switches[r["change"]].append(r)
    configs = []
    for (model, effort), group in models.items():
        configs.append(
            {
                "model": model,
                "effort": effort,
                "turns": len(group),
                "fresh": sum(r["fresh"] for r in group),
                "cached": sum(r["cached"] for r in group),
                "output": sum(r["output"] for r in group),
                "median_fresh": median(r["fresh"] for r in group),
                "median_output": median(r["output"] for r in group),
                "retries": sum(r["retries"] for r in group),
                "checks": sum(
                    r["progress"] in ("Check passed", "Check failed") for r in group
                ),
                "passed": sum(r["progress"] == "Check passed" for r in group),
                "rated": sum(r["outcome"] in OUTCOMES for r in group),
                "solved": sum(r["outcome"] == "solved" for r in group),
            }
        )
    changes = []
    for key in ("same", "effort", "model"):
        group = switches[key]
        if group:
            changes.append(
                {
                    "change": key,
                    "samples": len(group),
                    "median_cache": round(
                        median(
                            100 * r["first_cached"] / r["first_input"] for r in group
                        ),
                        2,
                    ),
                    "median_fresh": median(
                        r["first_input"] - r["first_cached"] for r in group
                    ),
                    "zero_cache": sum(not r["first_cached"] for r in group),
                }
            )
    return {
        "models": sorted(configs, key=lambda c: (-c["turns"], c["model"], c["effort"])),
        "changes": changes,
    }


def history(store, session=None, task=None):
    if session:
        paths = [locate(store.root, session)]
    else:
        paths = sorted(
            p
            for p in (codex_home() / "sessions").glob("*/*/*/rollout-*.jsonl")
            if not p.is_symlink() and belongs(p, store.root)
        )
    by_id = {}
    skipped = 0
    for path in paths:
        try:
            rows = read_thread(path, store)
        except OSError:
            skipped += 1
            continue
        previous = None
        for row in rows:
            row["change"] = change(previous, row)
            if row["change"]:
                row["previous"] = {k: previous[k] for k in ("model", "effort", "id")}
            previous = row
            key = row["id"]
            row["thread"] = fingerprint("thread", path.name)[:8]
            if key in by_id and by_id[key]["calls"] >= row["calls"]:
                continue
            by_id[key] = row
    turns = []
    for r in by_id.values():
        if task is None or r["task"] == task:
            turns.append(r)
    turns.sort(key=lambda r: r["at"] or "", reverse=True)
    return {
        "turns": turns,
        "threads": len({r["thread"] for r in turns}),
        "skipped": skipped,
        **summarize(turns),
    }


def describe(data, limit):
    lines = [
        f"{len(data['turns'])} measured turns in {data['threads']} threads · {data['skipped']} unreadable"
    ]
    if data["models"]:
        lines.append(
            "\nCompleted turns · median tokens per turn · checks and ratings are separate"
        )
        lines.append(
            f"{'Model / effort':<32} {'Turns':>6} {'Fresh':>10} {'Output':>9} {'Passed':>8} {'Solved':>8}"
        )
        for m in data["models"]:
            name = m["model"] + " / " + m["effort"]
            passed = f"{m['passed']}/{m['checks']}" if m["checks"] else "—"
            solved = f"{m['solved']}/{m['rated']}" if m["rated"] else "—"
            lines.append(
                f"{name:<32} {m['turns']:>6} {m['median_fresh']:>10,} {m['median_output']:>9,} {passed:>8} {solved:>8}"
            )
    if data["changes"]:
        lines.append("\nFirst request in adjacent turns · descriptive only")
        for d in data["changes"]:
            label = {
                "same": "Unchanged",
                "effort": "Effort changed",
                "model": "Model changed",
            }[d["change"]]
            lines.append(
                f"{label:<15} {d['samples']:>4} samples · median {d['median_cache']}% cached · {d['median_fresh']:,} fresh"
            )
    if limit and data["turns"]:
        lines.append("\nRecent turns · local time")
        for r in data["turns"][:limit]:
            at = (
                datetime.fromisoformat(r["at"]).astimezone().strftime("%Y-%m-%d %H:%M")
                if r["at"]
                else "Time unknown"
            )
            lines.append(
                f"{r['id']}  {at}  {r['model']} {r['effort']} · {display_task(r)} · {r['fresh']:,} fresh · {r['output']:,} output · {r['progress']} · {r['outcome'] or r['phase']}"
            )
    return "\n".join(lines)
