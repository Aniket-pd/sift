"""Offline advice for the next Codex request. Never change a user's settings."""

import json
import re
from collections import defaultdict
from functools import lru_cache

from .activity import model_slug
from .history import history
from .tasks import TaskDetector, task_fields
from .usage import codex_home

LEVELS = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
    "persistent",
)
# Targets, not performance estimates. Pick only from the user's visible catalog.
RULES = {
    "docs": ("luna", "low", "Start light for a writing or editing task."),
    "explain": ("luna", "low", "A direct explanation usually needs little reasoning."),
    "maintenance": ("luna", "low", "Use low effort for routine repository work."),
    "workflow": ("terra", "low", "Use a lighter setting for app actions."),
    "design": (
        "terra",
        "medium",
        "Use a visual model for layout and interaction work.",
    ),
    "feature": (
        "sol",
        "medium",
        "Use moderate reasoning for implementation and checks.",
    ),
    "refactor": ("sol", "medium", "Allow room to check behavior across edits."),
    "test": ("sol", "medium", "Balance test coverage with reasoning overhead."),
    "research": ("sol", "medium", "Allow room to compare evidence and sources."),
    "review": ("astra", "high", "Prioritize finding regressions and edge cases."),
    "bugfix": ("astra", "high", "Prioritize diagnosis to avoid repeated fixes."),
}


@lru_cache(maxsize=2)
def _catalog(path, stamp):
    try:
        data = json.loads(path.read_bytes())
        entries = data.get("models") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return {}
    except (OSError, ValueError):
        return {}
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("visibility") != "list":
            continue
        slug = model_slug(entry.get("slug"))
        levels = entry.get("supported_reasoning_levels")
        if not slug or not isinstance(levels, list):
            continue
        supported = tuple(
            x["effort"]
            for x in levels
            if isinstance(x, dict) and x.get("effort") in LEVELS
        )
        if not supported:
            continue
        size = entry.get("context_window")
        capacity = size * 95 // 100 if type(size) is int and size > 0 else 0
        result[slug] = (supported, capacity)
    return result


def catalog():
    path = codex_home() / "models_cache.json"
    try:
        stat = path.stat()
        if stat.st_size > 16_000_000:
            return {}
        return _catalog(path, (stat.st_mtime_ns, stat.st_size))
    except OSError:
        return {}


def family_model(models, family):
    def version(name):
        return tuple(map(int, re.findall(r"\d+", name)))

    choices = [s for s in models if re.fullmatch(r"gpt-\d+(?:\.\d+)?-" + family, s)]
    return max(choices, key=version, default=None)


def title(model, effort):
    pretty = re.sub(
        r"^gpt-([\d.]+)-(\w+)$",
        lambda m: "GPT-" + m[1] + " " + m[2].capitalize(),
        model,
    )
    return pretty + " · " + effort.capitalize()


BLOCKERS = {
    "dependency": "Check the test runner and project dependencies before changing models.",
    "permission": "Check the command and its permissions before changing models.",
    "network": "Check network access before retrying. More reasoning won’t restore connectivity.",
}


def rated_choice(rows, task, models, exclude, complexity="standard"):
    # Require comparable alternatives. Count failed and partial attempts in token use.
    groups = defaultdict(list)
    for r in rows:
        key = r["model"], r["effort"]
        if (
            r["id"] != exclude
            and r["phase"] == "completed"
            and r["task"] == task
            and r.get("complexity", "standard") == complexity
            and not r.get("blocker")
            and r["outcome"] in ("solved", "partial", "failed")
            and key[0] in models
            and key[1] in models[key[0]][0]
            and r["task_confidence"] != "low"
        ):
            groups[key].append(r)
    trials = []
    for pair, group in groups.items():
        if len(group) < 3:
            continue
        solved = sum(r["outcome"] == "solved" for r in group)
        tokens = sum(r["fresh"] + r["output"] for r in group)
        trials.append(
            (-solved / len(group), tokens / max(1, solved), pair, solved, len(group))
        )
    if len(trials) >= 2:
        rate, _, pair, solved, n = min(trials)
        if -rate >= 0.8:
            return (
                *pair,
                f"You marked {solved}/{n} similar turns solved. Ranked by success, then fresh + output tokens per solve.",
            )
    return None


def suggest(m, models, rows=(), demanding=False):
    task = m.get("task")
    current = m.get("model")
    effort = m.get("effort")
    failed = m.get("progress") == "Check failed"
    demanding = demanding or m.get("complexity") == "complex"
    # Old clients supplied only a shell streak. Live clients have test-specific evidence.
    stuck = (
        failed and m["failed_checks"] >= 2
        if "failed_checks" in m
        else m.get("streak", 0) >= 2
    )
    uncertain = task not in RULES or m.get("task_confidence") == "low"
    if m.get("blocker") in BLOCKERS:
        return {"action": "Wait", "why": BLOCKERS[m["blocker"]], "basis": "setup"}
    if failed and m.get("tests") == "Unknown" and not stuck:
        return {
            "action": "Wait",
            "why": "The check exited without a test summary. Inspect the error first.",
            "basis": "unverified",
        }
    if not models:
        return {
            "action": "Wait",
            "why": "No local model catalog. Keep your current settings.",
            "basis": "unavailable",
        }
    if uncertain and not (stuck or failed or demanding):
        return {
            "action": "Wait",
            "why": "Task unclear. Keep your settings or choose Task type in Sift.",
            "basis": "uncertain",
        }
    family, target, why = RULES.get(task, RULES["feature"])
    basis = "task"
    if stuck or demanding:
        family, target = "astra", "high"
        why = (
            "Repeated failures. Check the error before retrying with deeper reasoning."
            if stuck
            else "Allow deeper reasoning for multi-step work or higher-risk changes."
        )
        basis = "retries" if stuck else "complexity"
    elif failed:
        family, target, why = (
            "astra",
            "high",
            "A check failed. Review the failure before trying a more involved fix.",
        )
        basis = "check"
    elif m.get("complexity") == "light" and task == "docs":
        why = "A small wording change usually needs little reasoning."
        basis = "light"
    preferred = family_model(models, family)
    if basis == "check" and current in models and effort in models[current][0]:
        # Try one effort step on the same model before paying to refill context.
        levels = sorted(models[current][0], key=LEVELS.index)
        if LEVELS.index(levels[-1]) >= LEVELS.index("high"):
            preferred = current
            target = effort
            if LEVELS.index(effort) < LEVELS.index("high"):
                target = levels[levels.index(effort) + 1]
            why = "Inspect the first failure. Try this effort on the same model before switching."
    personal = (
        rated_choice(rows, task, models, m.get("id"), m.get("complexity", "standard"))
        if basis in ("task", "light")
        else None
    )
    if personal:
        preferred, target, why = personal
        basis = "ratings"
    if not preferred:
        if current not in models:
            return {
                "action": "Wait",
                "why": "No compatible model found in your local catalog.",
                "basis": "unavailable",
            }
        preferred = current
        why = "Keep the available model and adjust reasoning for this task."

    def supported(model):
        if (
            basis == "check"
            and model == current
            and target in models[model][0]
            and preferred == current
        ):
            return target
        if failed or stuck or demanding:
            # Aim for high on complex work. Never step down on the same model during recovery.
            levels = sorted(models[model][0], key=LEVELS.index)
            floor = LEVELS.index("high")
            if (failed or stuck) and model == current and effort in levels:
                floor = max(floor, LEVELS.index(effort))
                if stuck and effort == "high" and "xhigh" in levels:
                    floor = LEVELS.index("xhigh")
            return next((e for e in levels if LEVELS.index(e) >= floor), levels[-1])
        return min(
            models[model][0],
            key=lambda e: (
                abs(LEVELS.index(e) - LEVELS.index(target)),
                LEVELS.index(e),
            ),
        )

    model = preferred
    fresh_start = None
    size = m.get("input", 0)
    limit = models[model][1]
    crowded = size and (not limit or size >= limit * 0.9)
    warm = size >= 16000 and (m.get("cache") or 0) >= 80 and m.get("samples", 0) >= 2
    if current != model and crowded and current not in models:
        return {
            "action": "Wait",
            "why": "Check context capacity before changing models.",
            "basis": "context",
        }
    if (
        current != model
        and current in models
        and (
            crowded
            or (warm and basis in ("task", "light", "ratings") and family != "astra")
        )
    ):
        fresh_start = title(model, supported(model))
        model = current
        why = (
            "The other model may not fit this context. Reconsider after a handoff."
            if crowded
            else "Keep the warm cache in this long thread. Switching models may repeat input."
        )
        basis = "context" if crowded else "cache"
    level = supported(model)
    action = (
        "Try next"
        if model != current
        else "Keep"
        if level == effort
        else "Adjust effort"
    )
    return {
        "model": model,
        "effort": level,
        "setting": title(model, level),
        "action": action,
        "why": why,
        "basis": basis,
        "fresh_start": fresh_start,
    }


def preview(draft):
    """Evaluate a draft in isolation. Do not attach it to a potentially unrelated session."""
    detector = TaskDetector()
    detector.message(draft)
    fields = task_fields(detector.guess(False, "No check seen"))
    fields["complexity"] = detector.complexity
    rec = suggest(fields, catalog())
    if rec.get("setting"):
        rec["action"] = "Draft"
    return {**fields, "recommendation": rec}


class Advisor:
    def __init__(self, store):
        self.store = store
        self.rows = []
        self.stamp = None

    def advise(self, metrics, demanding=False):
        # Only load local history after six ratings are possible, and never on every poll.
        if self.store:
            folder = self.store.path / "ratings"
            try:
                stamp = folder.stat().st_mtime_ns if not folder.is_symlink() else None
            except OSError:
                stamp = None
            if stamp != self.stamp:
                self.stamp = stamp
                self.rows = []
                try:
                    if stamp and sum(1 for _ in folder.glob("*.json")) >= 6:
                        self.rows = [
                            r for r in history(self.store)["turns"] if r["outcome"]
                        ]
                except (OSError, ValueError):
                    pass
        return suggest(metrics, catalog(), self.rows, demanding)
