"""Local intent rules. Keep only fixed labels and flags after inspecting an event."""

import json
import re
from typing import NamedTuple

TASKS = (
    "feature",
    "bugfix",
    "refactor",
    "test",
    "review",
    "research",
    "docs",
    "design",
    "explain",
    "maintenance",
    "workflow",
    "other",
)


class Guess(NamedTuple):
    task: str
    reason: str
    confidence: str = "high"
    source: str = "request"


# Prefer the first requested action. Specific objects beat generic verbs at the
# same position, e.g. "add tests" vs "add an option and run tests".
_RULES = (
    (
        "review",
        "Requested an assessment",
        r"(?:review|audit|critique|inspect|assess|evaluate|analy[sz]e (?:this |the |my )?(?:repo|code|changes|diff))\b|(?:check|look (?:over|through))\b.{0,36}\b(?:diff|patch|pull request|my code|pr)\b|(?:do|give|perform)\b.{0,20}\b(?:review|audit)",
    ),
    (
        "research",
        "Requested investigation or comparison",
        r"research|reseach|compare|weigh|summari[sz]e (?:the )?research|look (?:it |this )?up|(?:find|figure) out how others|brainstorm|brainstrom|explore|look up|(?:find|search|study|read)\b.{0,44}\b(?:online|internet|web|papers?|sources?|alternatives|competitors)|search for",
    ),
    (
        "explain",
        "Asked for an explanation",
        r"explain|summari[sz]e|walk me through|what (?:are|is)|what[’\x27]s|how (?:many|much)|why|which (?:model|one)|give me (?:a |an )?(?:summary|overview)|tell me about|help me understand|tell me (?:what|why|how)|(?:what|how|why|when|where|which)\s+(?:do|does|did|is|are|was|were|should|can|could|would|we|this|to|the|i)\b",
    ),
    (
        "bugfix",
        "Requested a repair or diagnosis",
        r"fix|debug|look for (?:the |a )?(?:bug|issue)|solve (?:the |this )?(?:issue|bug|error)|get rid of (?:the )?(?:error|crash)|diagnose|troubleshoot|resolve|repair|patch (?:a |the )?(?:bug|crash|error)|(?:investigate|reproduce|find|stop)\b.{0,48}\b(?:why|crash|leak|failing|failure|bug|regression|error|hang|root cause)",
    ),
    (
        "refactor",
        "Requested a code restructuring",
        r"refactor|restructure|rewrite|convert|migrate|reorganize|simplify|deduplicate|decouple|extract|rename|clean up|split (?:up |out )?|move\b.{0,36}\b(?:into|to)|(?:remove|reduce)\b.{0,30}\bduplication|optimi[sz]e|make (?:this|it) (?:faster|more efficient)",
    ),
    (
        "docs",
        "Requested written documentation",
        r"document|(?:draft|write|generate|update|edit|add|create|prepare|revise|improve|make)\b.{0,56}\b(?:documentation|docs?|readme|changelog|guide|report|release notes|tutorial|docstrings?|comments?|handoff|[\w.-]+\.md)",
    ),
    (
        "test",
        "Requested testing or coverage",
        r"test|retest|verify (?:that |the )?(?:fix|change|patch|build)|(?:add|run|write|create|generate|build|increase|improve|expand|check|execute|cover)\b.{0,40}\b(?:tests?|specs|test cases?|coverage|checks|suite|pytest|jest|unittest)|(?:pytest|jest|swift test|go test|cargo test|npm test)",
    ),
    (
        "design",
        "Requested visual or interaction design",
        r"design|redesign|restyle|style|mock up|make (?:it|this) look|(?:make|create|change|build|adjust|show|improve|update|tweak|give|polish|draw|generate)\b.{0,50}\b(?:mock-?ups?|wireframes?|prototype|layout|spacing|colou?rs?|typography|font|icon|illustration|images?|logo|screenshot|ui|ux|visuals?|animations?)",
    ),
    (
        "maintenance",
        "Requested repository or environment work",
        r"commit|push|revert|chore|roll back|package|bump the version|rebase|merge|cherry-pick|deploy|release|publish|install|uninstall|configure|set up|(?:bump|upgrade|update|pin)\b.{0,30}\b(?:version|deps|dependencies|packages|sdk)|(?:open|create|submit|raise)\b.{0,20}\b(?:pr|pull request)|git (?:status|commit|push|pull|checkout|diff)",
    ),
    (
        "workflow",
        "Requested a tool or app action",
        r"(?:open|launch|fill|submit|upload|download|export|import|schedule|send|start|stop)\b(?: (?:up|out))? (?:my |the |this |a |an |all )?[\w-]+|(?:run|execute) (?:the |this |a |my )?(?:command|script|app|server|project|program|demo|tool|pipeline)",
    ),
    (
        "feature",
        "Requested new or changed behavior",
        r"implement|build|add|integrate|write (?:me )?(?:a |an |the )?(?:new )?(?:function|class|script|component|api|plugin|program|code)|remove (?:the |this )?(?:button|option|feature|panel|tab)|(?:make|give) (?:me |us )?(?:a|an|the) (?:new |small )?(?:tool|app|script|dashboard|website|page|service|api|component|extension|cli|plugin|function)|make (?:it |this )?(?:automatic|possible|easier)|enable|introduce|extend|support|automate|wire up|create|develop|allow|make\b.{0,40}\b(?:automatically|work|track|handle|support|show|detect|use)|(?:change|update|modify)\b.{0,48}\b(?:so|to|behavior|behaviour)",
    ),
)
ACTIONS = tuple(
    (task, reason, re.compile(r"\b(?:" + pattern + r")\b"))
    for task, reason, pattern in _RULES
)
RISK = re.compile(
    r"\b(?:architecture|race conditions?|deadlocks?|concurrency|data loss|production outage|"
    r"security audit|backwards? compatibility|database migrations?|distributed systems?|"
    r"across (?:multiple |all )?(?:packages|services|modules|repos(?:itories)?))\b"
)
STUDY = re.compile(r"\b(?:study|research|compare|investigate|analy[sz]e)\b")
APPLY = re.compile(r"\b(?:apply|implement|integrate|build|adapt|port)\b")
SMALL_EDIT = re.compile(
    r"\b(?:fix|correct|change|update|rename|replace|edit)\s+(?:(?:a|the|this|one|single|minor|small)\s+){0,3}"
    r"(?:typos?|spelling|punctuation|button (?:label|text)|label text|comment|docstring)\b"
)


def affirmative(pattern, text):
    return any(
        not NEGATED.search(text[max(0, m.start() - 48) : m.start()])
        for m in pattern.finditer(text)
    )


SYMPTOM = re.compile(
    r"\b(?:crash(?:es|ed|ing)?|broken|build (?:failed|fails|failure|error|errors)|(?:type|value|syntax|runtime|index|key|attribute|reference|import)error|does not work|stopped responding|bug|still fails?|failing|regression|stack trace|traceback|exception|not working|not showing|stopped working|isn[’\x27]t working|doesn['’]?t work|won['’]?t (?:start|load)|error (?:when|on|in)|hangs|times out|wrong result)\b"
)
FOLLOW = re.compile(
    r"(?:(?:yes|yeah|yep|ok(?:ay)?|sure|please|then|now|so|and|let['’]?s|just|thanks)\s*)*(?:(?:keep going|go on|go ahead|go for it|go for the next milestone|carry on|continue|proceed|do it|make it|finish it|try again|same|next)(?:\s+(?:please|with (?:it|this|that|the next (?:step|milestone))))?)?"
)
NEGATED = re.compile(
    r"\b(?:don['’]?t|do not|never|avoid|without|no need to|instead of|not)\s+(?:\w+\s+){0,2}$"
)


def request_text(value):
    """Extract the request portion only. No linked file is opened."""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if text.startswith("<send_user_message_question_reply>"):
        try:
            replies = json.loads(text.split(">", 1)[1].split("</", 1)[0])
            if not isinstance(replies, list):
                return ""
            text = " ".join(
                r["answer"]
                for r in replies
                if isinstance(r, dict) and isinstance(r.get("answer"), str)
            )
        except ValueError:
            return ""
    if text.startswith(
        (
            "# AGENTS.md",
            "<environment_context",
            "<turn_aborted",
            "<system",
            "<developer",
            "<context_mode",
            "<skill",
            "<instructions",
        )
    ):
        return ""
    header = re.search(r"(?im)^##\s+my request(?: for codex)?\s*:\s*", text)
    if header:
        text = text[header.end() :]
    elif text.startswith(("# Files mentioned", "# Context from my IDE")):
        return ""
    text = text[:8192]
    text = re.sub(
        r"(?is)<image\b.*?(?:</image>|$)|\x60\x60\x60.*?(?:\x60\x60\x60|$)", " ", text
    )
    text = re.sub(
        r"(?m)^(?:[ \t]*>|    |\t).*|https?://\S+|\x60[^\x60\n]*\x60", " ", text
    )
    return " ".join(text.lower().split())[:1200]


def action_typo(text):
    """Tolerate one stray internal keystroke in a long action verb."""
    verbs = {
        "implement": "feature",
        "integrate": "feature",
        "configure": "maintenance",
        "refactor": "refactor",
        "redesign": "design",
        "investigate": "research",
    }
    for match in re.finditer(r"(?:^|\b(?:please|to) )([a-z]{9,12})\b", text[:96]):
        pos, word = match.start(1), match[1]
        if NEGATED.search(text[:pos]):
            continue
        for i in range(1, len(word) - 1):
            kind = verbs.get(word[:i] + word[i + 1 :])
            if kind:
                return pos, Guess(kind, "Likely action verb with a typo", "medium")
    return None


def intent(text):
    if not text:
        return None
    candidates = []
    for kind, reason, pattern in ACTIONS:
        for match in pattern.finditer(text):
            # Avoid turning "build a parser and add tests" into a test request.
            if re.search(
                r"\b(?:and|then|also|before|after|to)\b|[,;]", match[0]
            ) and kind in ("test", "docs", "design"):
                continue
            if not NEGATED.search(text[max(0, match.start() - 48) : match.start()]):
                candidates.append((match.start(), Guess(kind, reason)))
                break
    typo = action_typo(text)
    if typo:
        candidates.append(typo)
    if candidates:
        position, guess = min(candidates, key=lambda pair: pair[0])
        if guess.task == "explain" and any(
            g.task == "research" and text[i:].startswith(("brainstorm", "brainstrom"))
            for i, g in candidates
        ):
            return Guess("research", "Requested brainstorming")
        if guess.task == "feature" and re.match(
            r"build (?:failed|fails|failure|errors?)\b", text[position:]
        ):
            return Guess("bugfix", "Reported a failing build", "medium")
        return guess if position < 80 else guess._replace(confidence="medium")
    if SYMPTOM.search(text) and not re.search(
        r"\b(?:do not|don['’]t|never)\s+(?:fix|debug|resolve)\b", text
    ):
        return Guess("bugfix", "Reported a failure", "medium")
    return None


def message_text(payload):
    parts = payload.get("content")
    if not isinstance(parts, list):
        return ""
    return "\n".join(
        p["text"]
        for p in parts
        if isinstance(p, dict)
        and p.get("type") in ("text", "input_text")
        and isinstance(p.get("text"), str)
    )


def file_kind(name):
    path = str(name).lower().replace("\\", "/")
    if path.endswith((".md", ".rst", ".mdx", ".adoc")):
        return "docs"
    if re.search(
        r"(?:^|/)(?:__tests__|tests?|specs?)/|(?:^|/)test_|(?:^|[./_-])(?:tests?|spec)\.\w+$",
        path,
    ) or re.search(r"Tests?\.\w+$", str(name)):
        return "test"
    return "code"


class TaskDetector:
    def __init__(self, prior=None):
        self.prior = prior
        self.request = None
        self.follow = False
        self.files = set()
        self.added_code = False
        self.search = False
        self.image = False
        self.maintenance = False
        self.failed_check = False
        self.edit_after_failure = False
        self.fixed_check = False
        self.demanding = False
        self.scope = None

    @property
    def complexity(self):
        if self.demanding:
            return "complex"
        return self.scope or "standard"

    def message(self, value):
        text = request_text(value)
        if not text:
            return
        study = affirmative(STUDY, text)
        apply = affirmative(APPLY, text)
        self.demanding |= affirmative(RISK, text) or (study and apply)
        guess = intent(text)
        if study and apply:
            guess = Guess("feature", "Research followed by implementation")
        elif study and not guess:
            guess = Guess("research", "Requested investigation")
        small = (
            affirmative(SMALL_EDIT, text)
            and len(text) <= 160
            and not re.search(
                r"\b(?:and|then|also|across|every|all|logic|behavior|api)\b|[;,+]", text
            )
            and not SYMPTOM.search(text)
        )
        if small and self.scope == "standard":
            return
        if small:
            guess = Guess("docs", "A narrow wording change")
        if guess:
            # A later small instruction cannot downgrade an earlier substantive request.
            self.scope = "light" if small and self.scope != "standard" else "standard"
            self.request = guess
        elif any(c.isalpha() for c in text) and FOLLOW.fullmatch(
            re.sub(r"[,!.?]+", "", text).strip()
        ):
            self.follow = True

    def item(self, item):
        kind = item.get("type")
        if kind == "UserMessage":
            self.message(message_text(item))
        elif kind == "FileChange" and item.get("status") != "failed":
            changes = item.get("changes") or {}
            if isinstance(changes, dict):
                for name, detail in changes.items():
                    file_type = file_kind(name)
                    self.files.add(file_type)
                    if (
                        file_type == "code"
                        and isinstance(detail, dict)
                        and detail.get("type") == "add"
                    ):
                        self.added_code = True
                if changes and self.failed_check:
                    self.edit_after_failure = True
        elif kind == "WebSearch" or (
            kind == "Extension" and item.get("kind") == "web.search"
        ):
            self.search = True
        elif kind == "Extension" and item.get("kind") == "image_gen.generation":
            self.image = True

    def command(self, cmd, check):
        if re.search(
            r"(?:^|[;&|]\s*)git\s+(?:commit|push|merge|rebase|cherry-pick)\b",
            cmd[:1024],
        ):
            self.maintenance = True
        if check == "Check failed":
            self.failed_check = True
            self.edit_after_failure = False
        elif self.edit_after_failure and check == "Check passed":
            self.fixed_check = True

    def guess(self, edited, check):
        if self.request:
            return self.request
        continuing = self.follow and self.prior
        if continuing and self.prior not in (
            "explain",
            "research",
            "review",
            "workflow",
        ):
            return Guess(
                self.prior, "Continuation of the preceding turn", "medium", "follow-up"
            )
        if self.files == {"docs"}:
            return Guess("docs", "Only documentation changed", "medium", "activity")
        if self.files == {"test"}:
            return Guess("test", "Only test files changed", "medium", "activity")
        if self.fixed_check:
            return Guess(
                "bugfix",
                "Failing check followed by an edit and a pass",
                "medium",
                "activity",
            )
        if self.image:
            return Guess("design", "Image generation observed", "medium", "activity")
        if (
            continuing
            and self.prior in ("explain", "research")
            and edited
            and check == "Check passed"
        ):
            return Guess(
                "feature",
                "Implementation and checks followed a discussion",
                "low",
                "activity",
            )
        if self.added_code:
            return Guess("feature", "New project files were added", "low", "activity")
        if not edited:
            if self.maintenance:
                return Guess(
                    "maintenance", "Git write operation observed", "medium", "activity"
                )
            if continuing:
                return Guess(
                    self.prior,
                    "Continuation of the preceding turn",
                    "medium",
                    "follow-up",
                )
            if self.search:
                return Guess("research", "Web search observed", "low", "activity")
            if check != "No check seen":
                return Guess("test", "Test command observed", "low", "activity")
        return None


def task_fields(guess, manual=None):
    if manual in TASKS:
        return {
            "task": manual,
            "task_source": "manual",
            "task_reason": "Your selection",
            "task_confidence": None,
        }
    return {
        "task": guess.task if guess else None,
        "task_source": guess.source if guess else "unknown",
        "task_reason": guess.reason if guess else "Insufficient evidence",
        "task_confidence": guess.confidence if guess else None,
    }


def display_task(m):
    if not m.get("task"):
        return "Unclassified"
    if m.get("task_source") == "manual":
        return m["task"] + " (manual)"
    return f"{m['task']} (auto, {m['task_confidence']})"
