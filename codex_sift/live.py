"""Tail the active checkout's session without polling a model or writing to its history."""

import hashlib
import json
import os
import sys
import time

from .activity import Activity, consume, turn_key
from .history import tracker
from .recommend import BLOCKERS, Advisor
from .store import atomic_write
from .tasks import display_task
from .usage import locate


def advice(m):
    """Return one highest-priority suggestion. Thresholds are heuristics, not quota rules."""
    if m.get("blocker") in BLOCKERS:
        return ("setup", 1, BLOCKERS[m["blocker"]])
    if m["streak"] >= 2:
        return (
            "loop",
            2 if m["streak"] >= 4 else 1,
            "A command failed repeatedly. Inspect the first error and change approach before retrying.",
        )
    if m["progress"] == "Check failed":
        return (
            "failed",
            1,
            "The last test command failed. Check the first failure before continuing.",
        )
    pct = m["pct"] or 0
    if pct >= 90:
        return (
            "near-limit",
            2,
            "Context reached 90%. Save a short handoff before the next major change.",
        )
    if m["most_reads"] >= 4:
        return (
            "reread",
            1,
            "The same file selection was read four times. Reuse the earlier result or inspect just the diff.",
        )
    if (
        m["samples"] >= 4
        and m["cache"] is not None
        and m["cache"] < 70
        and m["fresh"] >= 10000
    ):
        return (
            "cache",
            1,
            "Cache reuse is low. Keep the same model and avoid resending unchanged files.",
        )
    if pct >= 80:
        return (
            "context",
            1,
            "Context reached 80%. Finish related work here and prepare a handoff before changing tasks.",
        )
    if m["progress"] == "Recheck after edits":
        return (
            "recheck",
            0 if m["active"] else 1,
            "Files changed after verification. Run the relevant checks again.",
        )
    if m["progress"] == "Unverified":
        return (
            "unverified",
            0,
            "No passing test summary was visible. Review the check output.",
        )
    if (
        m["calls"] >= 12
        and (m["fresh"] >= 25000 or m["output"] >= 10000 or m["tools"] >= 30)
        and m["progress"] == "No check seen"
    ):
        return (
            "check",
            1,
            "This turn has grown without a visible check. Review progress and verify any changes.",
        )
    if not m["calls"] and not m["active"]:
        return ("idle", 0, "Waiting for Codex activity in this checkout.")
    return (
        "ok",
        0,
        "No action needed."
        if not m["active"]
        else "No action needed. Continue with the current task.",
    )


class Alerts:
    def __init__(self):
        self.last = {}
        self.previous = None

    def update(self, m, now, recent=True):
        reason, level, text = advice(m)
        key = (reason, level)
        changed = self.previous != key
        self.previous = key
        notify = bool(
            level and changed and recent and now - self.last.get(key, -1e10) >= 600
        )
        if notify:
            self.last[key] = now
        return dict(m, reason=reason, level=level, advice=text, notify=notify)


def cursor_digest(file, offset):
    """Bound the cost of validating the consumed prefix even for huge rollouts."""
    digest = hashlib.sha256()
    file.seek(0)
    digest.update(file.read(min(offset, 512)))
    file.seek(max(0, offset - 512))
    digest.update(file.read(min(offset, 512)))
    return digest.digest()


class Monitor:
    def __init__(self, root, session=None, store=None):
        self.store = store
        self.advisor = Advisor(store)
        self.root, self.session = root, session
        self.path = None
        self.identity = None
        self.stamp = None
        self.anchor = None
        self.offset = 0
        self.activity = Activity()
        self.alerts = Alerts()
        self.scan = -1e9
        self.mtime = 0

    def poll(self, force=False):
        now = time.monotonic()
        if force or now - self.scan >= 5:
            self.scan = now
            self.path = locate(self.root, self.session)
        if not self.path:
            return None
        try:
            st = self.path.stat()
        except FileNotFoundError:
            self.scan = -1e9
            return None
        if self.stamp != (self.path, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size):
            with self.path.open("rb") as file:
                st = os.fstat(file.fileno())
                identity = (self.path, st.st_dev, st.st_ino)
                if (
                    identity != self.identity
                    or st.st_size < self.offset
                    or st.st_size == self.offset
                    or (self.offset and self.anchor != cursor_digest(file, self.offset))
                ):
                    self.identity = identity
                    self.activity = tracker(self.path, self.store)
                    self.alerts = Alerts()
                    self.offset = 0
                file.seek(self.offset)
                self.offset = consume(file, self.activity, self.offset)
                self.anchor = cursor_digest(file, self.offset)
                self.stamp = (*identity, st.st_mtime_ns, st.st_size)
                self.mtime = st.st_mtime
        metrics = self.activity.metrics()
        metrics["id"] = turn_key(self.path, self.activity)
        metrics["phase"] = self.activity.phase
        metrics["recommendation"] = self.advisor.advise(
            metrics, self.activity.detector.demanding
        )
        return self.alerts.update(metrics, now, time.time() - self.mtime < 120)


def public_data(monitor, metrics):
    # Publish only aggregates and restricted metadata. Never serialize events.
    return {
        "task": metrics,
        "series": monitor.activity.records if metrics else [],
        "heartbeat": int(time.time()),
    }


def publish(store, data):
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    atomic_write(
        store.path / "live.js", ("window.siftLive(" + payload + ");\n").encode()
    )


def terminal(m):
    if not m:
        return "Sift · Waiting for a local Codex session"

    def percent(v):
        return "—" if v is None else f"{v:.1f}%"

    rec = m.get("recommendation") or {}
    tip = " · ".join(
        filter(None, [rec.get("action"), rec.get("setting"), rec.get("why")])
    )
    if rec.get("fresh_start"):
        tip += " New chat · " + rec["fresh_start"]
    scope = (
        f" · {m['complexity']} scope" if m.get("task") and m.get("complexity") else ""
    )
    return (
        f"Sift · {'Working' if m['active'] else 'Idle'} · turn {m['turn']} · {m['calls']} requests\n"
        f"{m['model']} · {m['effort']} effort · {display_task(m)}{scope}\n"
        f"{tip}\n"
        f"Context {percent(m['pct'])}   Cache {percent(m['cache'])}   Fresh {m['fresh']:,}   Output {m['output']:,}\n"
        f"Tools {m['tools']}   Repeat reads {m['rereads']}   Retries {m['retries']}   Tests {m['tests']}\n"
        f"{m['progress']} · {m['advice']}"
    )


def watch(store, args):
    if not getattr(args, "panel", False):
        return follow(store, args)
    if args.once:
        raise ValueError("A live panel needs a continuous watcher.")
    from .panel import Panel

    panel = Panel(store)
    try:
        if args.json:
            print(json.dumps({"panel_url": panel.url}), flush=True)
        elif not sys.stdout.isatty():
            print(panel.url, flush=True)
        return follow(store, args, panel)
    finally:
        panel.close()


def follow(store, args, panel=None):
    # A long-lived watcher follows the next chat in the project unless explicitly pinned.
    if not args.session and not args.once:
        os.environ.pop("CODEX_THREAD_ID", None)
    monitor = Monitor(store.root, args.session, store)
    last = None
    beat = -100
    while True:
        m = monitor.poll()
        key = json.dumps(m)
        if key != last or time.monotonic() - beat >= 10:
            if panel:
                panel.update(m)
            if not args.once:
                publish(store, public_data(monitor, m))
            if args.json:
                print(
                    json.dumps(
                        m
                        or {
                            "active": False,
                            "level": 0,
                            "reason": "missing",
                            "advice": "Waiting for Codex in this checkout.",
                        }
                    ),
                    flush=True,
                )
            elif key != last:
                if sys.stdout.isatty() and not args.once:
                    print("\033[2J\033[H", end="")
                    if panel:
                        print(panel.url)
                print(terminal(m), flush=True)
                if m and m["notify"] and not args.once and sys.stdout.isatty():
                    print("\a", end="", flush=True)
            beat = time.monotonic()
            last = key
        if args.once:
            return 0
        time.sleep(2)
