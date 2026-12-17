"""Streaming task measurements from local Codex events. Store counts and hashes only."""

import hashlib
import json
import re
import shlex
from collections import Counter, deque

from .tasks import TaskDetector, message_text, task_fields
from .usage import counters, ratio


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


EFFORTS = {
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "ultra",
    "persistent",
    "max",
    "default",
}


def model_slug(value):
    # Only allow short model identifiers in the private report and terminal.
    if (
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", value)
        and not value.lower().startswith("sk-")
    ):
        return value
    return None


def effort_name(payload):
    value = payload.get("effort") or payload.get("reasoning_effort")
    return value if isinstance(value, str) and value in EFFORTS else None


def setting(values, fallback):
    if len(values) > 1:
        return "mixed"
    return next(iter(values), fallback or "unknown")


def turn_key(path, activity):
    # Forked threads can replay a parent turn. Stable IDs let us count it once.
    identity = activity.turn or (path.name, activity.turns)
    return fingerprint("sift-turn-v1", identity)[:12]


def check_blocker(output, code):
    """Only report specific setup failures. Never return command output."""
    if not code:
        return None
    tail = output[-8192:]
    if code == 127 or re.search(
        r"(?im)^(?:\S+: (?:line \d+: )?)?command not found:|"
        r"^[^\n]{1,128}: command not found$|^ModuleNotFoundError: No module named",
        tail,
    ):
        return "dependency"
    if code == 126 or re.search(
        r"(?im)^(?:bash|zsh|sh|env|npm ERR!|/bin/sh): [^\n]{0,120}(?:permission denied|operation not permitted)",
        tail,
    ):
        return "permission"
    if re.search(
        r"(?im)^(?:npm (?:err!|error) code (?:EAI_AGAIN|ENETUNREACH)|fatal: unable to access .*Could not resolve host)",
        tail,
    ):
        return "network"
    return None


def test_summary(output, code):
    """Recognize an explicit test summary. A zero process status alone proves no tests."""
    clean = re.sub(r"\x1b\[[\d;]*[a-zA-Z]", "", output[-65536:])
    runs = list(re.finditer(r"(?m)\bRan (\d+) tests?\s+in\b", clean))
    if runs:
        match = runs[-1]
        tail = clean[match.end() :]
        end = re.search(r"(?m)(?:^|│ )\s*(OK|FAILED)(?: \(([^)]*)\))?\s*$", tail)
        if end:
            details = (
                (end[2] or "")
                .replace("expected failures=", "expected=")
                .replace("unexpected successes=", "unexpected=")
            )
            counts = dict(re.findall(r"(\w+)=(\d+)", details))
            failed = sum(
                int(counts.get(k, 0)) for k in ("errors", "failures", "unexpected")
            )
            skipped = sum(int(counts.get(k, 0)) for k in ("skipped", "expected"))
            total = int(match[1])
            if end[1] == "FAILED" and not failed:
                return "Failed"
            if max(failed, skipped) > total:
                return "Failed" if failed else "Unknown"
            return label(total - failed - skipped, failed, skipped, code)
    # TAP, e.g. node --test
    tap = dict(re.findall(r"(?m)^(?:\d+│ )?# (pass|fail|skipped) (\d+)\s*$", clean))
    if "pass" in tap and "fail" in tap:
        return label(
            int(tap["pass"]), int(tap["fail"]), int(tap.get("skipped", 0)), code
        )
    swift = re.findall(r"Executed (\d+) tests?,? with (\d+) failures?", clean)
    if swift:
        n, f = map(int, swift[-1])
        return label(n - f, f, 0, code)
    tail = [re.sub(r"^\d+│ ", "", s).strip() for s in clean.splitlines()[-40:]]
    for line in reversed(tail):
        if "Test Suites:" in line:
            continue
        if not re.match(
            r"^(?:=+\s*)?(?:\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|warnings?|deselected)\b"
            r"|tests?:?\s+\d+|test result: (?:ok|FAILED)\.)",
            line,
            re.IGNORECASE,
        ):
            continue
        found = {
            k.lower(): int(v)
            for v, k in re.findall(
                r"\b(\d+)\s+(passed|failed|skipped|ignored|errors?|xfailed|pending|todo)\b",
                line,
                re.IGNORECASE,
            )
        }
        if found and ("passed" in found or "failed" in found):
            failed = sum(found.get(k, 0) for k in ("failed", "error", "errors"))
            skipped = sum(
                found.get(k, 0)
                for k in ("skipped", "ignored", "xfailed", "pending", "todo")
            )
            return label(found.get("passed", 0), failed, skipped, code)
    if any(
        re.match(r"^(?:--- FAIL: \S+|FAIL\s+\S+\s+(?:\d+\.\d+s|\[build failed\]))", s)
        for s in tail
    ):
        return "Failed"
    if any(
        re.fullmatch(r"ok\s+\S+\s+(?:\d+\.\d+s|\(cached\))(?:\s+coverage: .*)?", s)
        for s in tail
    ):
        return "Packages passed" if code == 0 else "Failed"
    return "Unknown"


def label(passed, failed, skipped, code):
    if passed < 0:
        return "Failed" if failed else "Unknown"
    total = passed + failed + skipped
    if not total:
        return "No tests"
    label = f"{passed}/{total} passed"
    if failed:
        label += f" · {failed} failed"
    if skipped:
        label += f" · {skipped} skipped"
    if not failed and code not in (None, 0):
        label += " · command failed"
    return label


def command_text(cmd):
    if isinstance(cmd, list):
        if len(cmd) >= 3 and cmd[-2] in ("-c", "-lc", "/c", "-Command"):
            return str(cmd[-1])
        return shlex.join([str(part) for part in cmd])
    return str(cmd or "")


def test_command(cmd):
    """Look for test executables, excluding quoted examples and file inspections."""
    if not re.search(r"test|jest|spec", cmd[:4096]):
        return False
    doc = None
    for line in cmd[:4096].splitlines():
        if doc is not None:
            if (line.lstrip("\t") if doc[1] else line) == doc[3]:
                doc = None
            continue
        if "<<" in line:
            # A single, complete heredoc can precede a separate test command.
            # Keep ambiguous redirections and embedded examples out of the count.
            doc = re.search(r"""(?<!<)<<(-?)\s*(['"]?)(\w+)\2\s*$""", line)
            if not doc or line.count("<<") != 1:
                break
            continue
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
            lexer.whitespace_split = True
            parts = []
            for token in [*lexer, ";"]:
                if token and set(token) <= set(";&|"):
                    if test_invocation(parts):
                        return True
                    parts = []
                else:
                    parts.append(token)
        except ValueError:
            continue
    return False


def test_invocation(parts):
    while parts:
        name = parts.pop(0).rsplit("/", 1)[-1]
        if "=" in name or name in ("env", "time", "npx", "exec", "command"):
            continue
        if name in ("codex-sift", "sift", "uv") and parts[:1] == ["run"]:
            parts.pop(0)
            if "--" in parts:
                parts = parts[parts.index("--") + 1 :]
            continue
        if re.fullmatch(r"python[0-9.]*", name):
            if parts[:1] == ["-m"]:
                return parts[1:2] in (["pytest"], ["unittest"])
            if parts[:1] and parts[0].endswith("/sift"):
                continue
            return bool(parts and re.search(r"(?:^|/)test[_-][\w.-]+\.py$", parts[0]))
        if name in ("pytest", "vitest", "jest", "rspec"):
            return True
        if name in (
            "go",
            "swift",
            "cargo",
            "dotnet",
            "npm",
            "pnpm",
            "yarn",
            "mvn",
            "bun",
            "gradle",
            "gradlew",
            "xcodebuild",
        ):
            return "test" in parts or "test:ci" in parts
        return name == "node" and "--test" in parts
    return False


def context_percent(used, window):
    """Keep the displayed tenth on the correct side of each alert boundary."""
    if not used or not window:
        return None
    value = round(ratio(used, window), 1)
    if value in (80, 90, 100) and 100 * used < int(value) * window:
        return value - 0.1
    if value == 100 and used > window:
        # Preserve over-limit status, even for a one-token excess.
        return ratio(used, window)
    return value


class Activity:
    def __init__(self, label_lookup=None):
        self.label_lookup = label_lookup
        self.phase = "unfinished"
        self.window = 0
        self.sample_window = 0
        self.records = []
        self.responses = set()
        self.recent = deque(maxlen=10)
        self.cache_model = None
        self.previous = None
        self.modern = False
        self.turn = None
        self.turns = 0
        self.reset(None)
        self.running = False

    def task_info(self):
        labels = self.label_lookup(self) if self.label_lookup and self.turns else {}
        prediction = self.detector.guess(self.edited, self.last_check)
        return {
            **task_fields(prediction, labels.get("task")),
            "outcome": labels.get("outcome"),
        }

    def reset(self, turn):
        prior = None
        if self.phase == "completed":
            result = self.task_info()
            if result["task_confidence"] != "low":
                prior = result["task"]
        self.detector = TaskDetector(prior)
        self.turn = turn
        self.window_declared = False
        self.context_model = self.context_effort = None
        self.models, self.efforts = set(), set()
        self.edited = False
        self.phase = "unfinished"
        self.running = True
        self.totals = Counter()
        self.calls = 0
        self.tools = 0
        self.wrappers = 0
        self.item_ids = set()
        self.reads = Counter()
        self.rereads = 0
        self.failed = Counter()
        self.streak = 0
        self.retries = 0
        self.tests = "Unknown"
        self.last_check = "No check seen"
        self.test_failed = False
        self.blocker = None
        self.failed_checks = 0
        self.changed = False
        self.legacy_commands = {}
        self.legacy_ends = set()
        self.has_items = False

    def token(self, value, payload=None):
        payload = payload or {}
        model = model_slug(payload.get("model")) or self.context_model
        effort = effort_name(payload) or self.context_effort
        if model:
            self.models.add(model)
        if effort:
            self.efforts.add(effort)
        incoming, cached, output = value
        if (
            not self.calls
            and model
            and self.cache_model
            and model != self.cache_model
            and not self.window_declared
        ):
            # A different model can have a different context limit. Don't
            # silently borrow the previous model's denominator.
            self.window = 0
        self.sample_window = self.window
        self.calls += 1
        self.totals.update(fresh=incoming - cached, cached=cached, output=output)
        if model != self.cache_model:
            self.recent.clear()
            self.cache_model = model
        self.recent.append(value)
        self.records.append([incoming, cached, output])

    def read(self, path, selector, cwd=""):
        key = fingerprint(cwd, path, selector)
        self.rereads += int(self.reads[key] > 0)
        self.reads[key] += 1

    def edit(self):
        self.edited = True
        self.reads.clear()
        self.streak = 0
        if self.last_check != "No check seen":
            self.changed = True

    def command(self, item):
        cmd = command_text(item.get("command"))
        cwd = str(item.get("cwd") or "")
        code = item.get("exit_code")
        if not isinstance(code, int):
            return
        out = str(item.get("aggregated_output") or "")
        key = fingerprint(cwd, cmd.strip())
        if cmd and self.failed[key]:
            self.retries += 1
        if code and cmd:
            self.failed[key] += 1
        elif cmd:
            self.failed.pop(key, None)
        self.streak = self.failed[key]
        is_check = test_command(cmd)
        if is_check:
            self.tests = test_summary(out, code)
            self.blocker = check_blocker(out, code) if self.tests == "Unknown" else None
            self.changed = False
            self.test_failed = bool(code or "failed" in self.tests.lower())
            passed = "passed" in self.tests and not self.tests.startswith("0/")
            self.last_check = (
                "Check failed"
                if self.test_failed
                else ("Check passed" if passed else "Unverified")
            )
            if self.last_check == "Check passed":
                self.failed_checks = 0
            elif self.test_failed and not self.blocker and self.tests != "Unknown":
                self.failed_checks += 1
        self.detector.command(cmd, self.last_check if is_check else None)
        if code:
            return
        reads = [
            c
            for c in item.get("parsed_cmd") or []
            if isinstance(c, dict) and c.get("type") == "read"
        ]
        for read in reads:
            self.read(read.get("path") or read.get("name"), read.get("cmd") or cmd, cwd)
        if not reads and re.fullmatch(
            r"\s*(?:\S*/)?(?:cat|head|tail|less|sed\s+-n)\s+[^;&|<>]+", cmd
        ):
            self.read("", cmd.strip(), cwd)

    def item(self, item):
        self.detector.item(item)
        kind = item.get("type")
        if kind not in (
            "CommandExecution",
            "McpToolCall",
            "FileChange",
            "ImageView",
            "WebSearch",
            "Extension",
            "DynamicToolCall",
            "CollabAgentToolCall",
        ):
            return
        key = item.get("id")
        if key and key in self.item_ids:
            return
        if key:
            self.item_ids.add(key)
        self.has_items = True
        self.tools += 1
        if kind == "CommandExecution":
            self.command(item)
        elif kind == "FileChange" and item.get("status") != "failed":
            self.edit()
        elif kind == "McpToolCall" and str(item.get("tool", "")).endswith(
            ("read_file", "read_text_file")
        ):
            self.read(item.get("tool"), item.get("arguments"))

    def begins_turn(self, record):
        p = record.get("payload")
        if not isinstance(p, dict):
            return False
        if record.get("type") == "token_usage_record":
            return bool(
                p.get("turn_id")
                and p["turn_id"] != self.turn
                and p.get("response_id") not in self.responses
                and counters(p.get("usage"))
            )
        started = record.get("type") == "event_msg" and p.get("type") == "task_started"
        if not started and record.get("type") != "turn_context":
            return False
        tid = p.get("turn_id")
        return tid != self.turn if tid else started or not self.running

    def accept(self, record):
        kind = record.get("type")
        p = record.get("payload") or {}
        if not isinstance(p, dict):
            return
        event = p.get("type")
        if kind == "turn_context" or (kind == "event_msg" and event == "task_started"):
            if self.begins_turn(record):
                self.reset(p.get("turn_id"))
                self.turns += 1
            self.context_model = model_slug(p.get("model")) or self.context_model
            self.context_effort = effort_name(p) or self.context_effort
            if type(p.get("model_context_window")) is int:
                self.window = p["model_context_window"]
                self.window_declared = True
        elif kind == "token_usage_record":
            if self.begins_turn(record):
                self.reset(p["turn_id"])
                self.turns += 1
            count = counters(p.get("usage"))
            key = p.get("response_id")
            if count and (not key or key not in self.responses):
                if not self.modern:
                    self.modern = True
                    self.records.clear()
                    self.recent.clear()
                    self.calls = 0
                    self.totals.clear()
                    self.models.clear()
                    self.efforts.clear()
                if key:
                    self.responses.add(key)
                self.token(count, p)
        elif kind == "event_msg":
            if event == "user_message":
                self.detector.message(p.get("message"))
            elif event == "token_count":
                info = p.get("info") or {}
                if type(info.get("model_context_window")) is int:
                    self.window = info["model_context_window"]
                    self.window_declared = True
                if self.modern:
                    return
                total = counters(info.get("total_token_usage"))
                if total and self.previous == total:
                    return
                value = counters(info.get("last_token_usage"))
                if total:
                    if self.previous:
                        delta = tuple(x - y for x, y in zip(total, self.previous))
                        if min(delta) >= 0 and delta[1] <= delta[0]:
                            value = delta
                    elif not self.records and not value:
                        value = total
                    self.previous = total
                if value:
                    self.token(value)
            elif event in ("task_complete", "turn_aborted", "task_aborted"):
                self.phase = "completed" if event == "task_complete" else "aborted"
                self.running = False
            elif event == "item_completed":
                self.item(p.get("item") or {})
            elif event == "exec_command_end" and not self.has_items:
                self.legacy_ends.add(p.get("call_id"))
                self.command(p)
        elif kind == "response_item":
            if event == "message" and p.get("role") == "user":
                self.detector.message(message_text(p))
            elif event in ("function_call", "custom_tool_call"):
                self.wrappers += 1
                if not self.has_items and p.get("name") in (
                    "exec_command",
                    "shell",
                    "shell_command",
                ):
                    try:
                        arg = json.loads(p.get("arguments") or "{}")
                        self.legacy_commands[p.get("call_id")] = arg
                    except ValueError:
                        pass
            elif event == "function_call_output" and not self.has_items:
                cid = p.get("call_id")
                arg = self.legacy_commands.pop(cid, None)
                if arg and cid not in self.legacy_ends:
                    output = str(p.get("output", ""))
                    code = re.search(
                        r"(?:Process exited with code |Exit code: )(-?\d+)", output
                    )
                    if code:
                        self.command(
                            {
                                "command": arg.get("cmd") or arg.get("command"),
                                "cwd": arg.get("workdir"),
                                "exit_code": int(code[1]),
                                "aggregated_output": output,
                            }
                        )

    def metrics(self):
        model_changed = (
            self.context_model is not None and self.context_model != self.cache_model
        )
        # The first events of a turn can announce a new model or window
        # before the request's own token counters arrive. Retain the series
        # but never divide a previous request by the new window.
        waiting = not self.calls and (
            model_changed or self.window != self.sample_window
        )
        window = (
            0 if waiting and model_changed and not self.window_declared else self.window
        )
        usage = self.records[-1][0] if self.records and not waiting else 0
        recent = () if not self.calls and model_changed else self.recent
        cache = ratio(sum(x[1] for x in recent), sum(x[0] for x in recent))
        repeat = max(self.reads.values(), default=0)
        return {
            **self.task_info(),
            "active": self.running,
            "model": setting(self.models, self.context_model),
            "effort": setting(self.efforts, self.context_effort),
            "cached": self.totals["cached"],
            "turn": self.turns,
            "calls": self.calls,
            "input": usage,
            "window": window,
            "pct": context_percent(usage, window),
            "cache": round(cache, 1) if recent else None,
            "samples": len(recent),
            "fresh": self.totals["fresh"],
            "output": self.totals["output"],
            "tools": self.tools
            if self.has_items
            else max(self.wrappers, len(self.legacy_ends)),
            "rereads": self.rereads,
            "most_reads": repeat,
            "retries": self.retries,
            "streak": self.streak,
            "blocker": self.blocker,
            "failed_checks": self.failed_checks,
            "complexity": self.detector.complexity,
            "tests": self.tests + (" · before edits" if self.changed else ""),
            "progress": "Recheck after edits" if self.changed else self.last_check,
        }


def consume(file, activity, offset=0, before=None):
    """Read only complete event lines. Share parsing and deduplication with history."""
    for line in file:
        if not line.endswith(b"\n"):
            break
        offset += len(line)
        if not any(
            x in line[:256]
            for x in (
                b"token_usage_record",
                b"turn_context",
                b"task_started",
                b"task_complete",
                b"task_aborted",
                b"turn_aborted",
                b"item_completed",
                b"user_message",
                b'"message"',
                b"token_count",
                b"exec_command_end",
                b"function_call",
                b"custom_tool_call",
            )
        ):
            continue
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                if before is not None:
                    before(row)
                activity.accept(row)
        except (
            ValueError,
            TypeError,
            AttributeError,
            IndexError,
            KeyError,
        ):
            continue
    return offset
