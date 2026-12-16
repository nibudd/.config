from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STATES = (
    "requirements",
    "orient",
    "design",
    "direct",
    "plan",
    "implement",
    "review",
    "fix",
    "wrap",
    "pr_review",
    "pr_fix",
    "done",
)
KINDS = ("feature", "bug", "recovery", "foundation")
TIERS = ("low", "standard", "high")
PROFILES = ("full", "lean")
REVIEWERS = ("human", "agent")
LANDINGS = ("local", "pr")
DECISION_STATUSES = ("agreed", "proposed", "delegated")
QUESTION_STATUSES = ("open", "resolved", "accepted")
CHECK_KINDS = ("command", "new_test", "planned", "none")
BASELINES = ("pass", "fail", "new", "planned")
STEPS_BEFORE_SUMMARY = {"full": 5, "lean": None}
STEP_STATUSES = ("todo", "done")
REVERSE_COSTS = ("high", "medium", "low")
DECK_MODES = ("on", "off")
NOTIFY_LEVELS = ("off", "stops", "transitions")
SLIDE_ORDER = ("problem", "map", "questions", "trace", "status", "decisions", "notes")
GENERATED_SLIDES = ("status", "decisions", "notes")
LOG_ON_STATUS = 8
SETTABLE = {
    "kind": KINDS,
    "tier": TIERS,
    "profile": PROFILES,
    "reviewer": REVIEWERS,
    "landing": LANDINGS,
    "waiting_on": None,
    "deck": DECK_MODES,
    "notify": NOTIFY_LEVELS,
    "deck_url": None,
}

FINISHED = "finished"

RETURN = "<return>"

PR_REVIEW_TRANSITIONS: dict[tuple[str, str], tuple[str, str | None]] = {
    ("wrap", "agent_review"): ("pr_review", None),
    ("pr_review", "clean"): ("done", None),
    ("pr_review", "approved"): ("pr_fix", None),
    ("pr_fix", "clean"): ("done", None),
    ("pr_fix", "survives"): ("done", None),
}

# (state, guard) -> (next state, state to push on the return stack on the way in)
TRANSITIONS: dict[tuple[str, str], tuple[str, str | None]] = {
    ("requirements", "ready"): ("orient", None),
    ("requirements", "return"): (RETURN, None),
    ("orient", "understood"): ("design", None),
    ("orient", "return"): (RETURN, None),
    ("design", "decided"): ("direct", None),
    ("design", "return"): (RETURN, None),
    ("design", "approach_changed"): ("direct", None),
    ("design", "new_criterion"): ("requirements", "design"),
    ("design", "gap"): ("orient", "design"),
    ("direct", "accepted"): ("plan", None),
    ("direct", "new_decision"): ("design", None),
    ("plan", "approved"): ("implement", None),
    ("plan", "contradicts"): ("direct", None),
    ("implement", "next_step"): ("implement", None),
    ("implement", "summarized"): ("implement", None),
    ("implement", "done"): ("review", None),
    ("implement", "gate"): ("design", "implement"),
    ("implement", "contradicts"): ("direct", None),
    ("review", "approved"): ("fix", None),
    ("review", "clean"): ("wrap", None),
    ("review", "carried"): ("wrap", None),
    ("fix", "clean"): ("wrap", None),
    ("fix", "survives"): ("fix", None),
    ("fix", "approach"): ("direct", None),
    ("wrap", "fix_carried"): ("fix", None),
    ("wrap", "suite_fails"): ("implement", None),
    ("wrap", "done"): ("done", None),
    **PR_REVIEW_TRANSITIONS,
}

# The lean profile serves autonomous runs: no Orient or Direct, and one review round with no re-review of the fix.
LEAN_TRANSITIONS: dict[tuple[str, str], tuple[str, str | None]] = {
    ("requirements", "ready"): ("plan", None),
    ("requirements", "return"): (RETURN, None),
    ("design", "decided"): ("plan", None),
    ("design", "return"): (RETURN, None),
    ("design", "approach_changed"): ("plan", None),
    ("design", "new_criterion"): ("requirements", "design"),
    ("plan", "approved"): ("implement", None),
    ("implement", "next_step"): ("implement", None),
    ("implement", "done"): ("review", None),
    ("implement", "gate"): ("design", "implement"),
    ("implement", "contradicts"): ("plan", None),
    ("review", "approved"): ("fix", None),
    ("review", "clean"): ("wrap", None),
    ("review", "carried"): ("wrap", None),
    ("fix", "fixed"): ("wrap", None),
    ("wrap", "fix_carried"): ("fix", None),
    ("wrap", "suite_fails"): ("implement", None),
    ("wrap", "done"): ("done", None),
    **PR_REVIEW_TRANSITIONS,
}

PROFILE_TRANSITIONS = {"full": TRANSITIONS, "lean": LEAN_TRANSITIONS}

# The guard that "finished" resolves to when the return stack is empty.
FORWARD = {
    "full": {"requirements": "ready", "orient": "understood", "design": "decided"},
    "lean": {"requirements": "ready", "design": "decided", "fix": "fixed"},
}

DEFAULT_OWNED_PATHS = (
    "**/terraform/**",
    "**/*.tf",
    "**/migrations/**",
    ".github/workflows/**",
    "**/Dockerfile*",
    "**/docker-compose*.yml",
    "**/pyproject.toml",
    "**/package.json",
    "**/uv.lock",
    "**/poetry.lock",
    "**/package-lock.json",
    "**/*secret*",
    "**/*auth*/**",
    "**/*permission*",
)

WORKTREE_COPY_PATTERNS = ("**/.claude/*.local.json",)

ACCEPTANCE_LINE = re.compile(r"^- (A\d{2,}): \S")
QUESTION_LINE = re.compile(r"^- (Q\d{2,}) \[(\w+)\]: \S")
ID = re.compile(r"^([A-Z])(\d{2,})$")


class TransitionError(ValueError):
    pass


def derive_key(ticket: str | None, repo: str, branch: str) -> str:
    if ticket:
        return ticket
    return f"{repo.lstrip('.')}_{branch.replace('/', '_')}"


def worktree_path(root: Path, repo: Path, branch: str) -> Path:
    return root / derive_key(None, repo.name, branch)


@dataclass(frozen=True)
class WorktreeFacts:
    exists: bool
    dirty: bool
    commits_ahead: int
    pr_state: str | None = None
    has_remote_branch: bool = True


class Landing(ABC):
    def decide(self, facts: WorktreeFacts) -> tuple[str, str | None]:
        if not facts.exists:
            return "skipped", "the worktree is already gone"
        reason = "the worktree has uncommitted changes" if facts.dirty else self.keep_reason(facts)
        return ("kept", reason) if reason else ("removed", None)

    @abstractmethod
    def keep_reason(self, facts: WorktreeFacts) -> str | None: ...

    @abstractmethod
    def start_point(self, default: str) -> str: ...

    @abstractmethod
    def branch_to_sync(self, default: str) -> str | None: ...


class LocalLanding(Landing):
    def start_point(self, default: str) -> str:
        return default

    def branch_to_sync(self, default: str) -> str | None:
        return default

    def keep_reason(self, facts: WorktreeFacts) -> str | None:
        if facts.commits_ahead:
            return f"the branch has {facts.commits_ahead} commit(s) that are not on the base branch"
        return None


class PrLanding(Landing):
    def start_point(self, default: str) -> str:
        return f"origin/{default}"

    def branch_to_sync(self, default: str) -> str | None:
        return None

    def keep_reason(self, facts: WorktreeFacts) -> str | None:
        if facts.pr_state is None:
            return "the branch has no pull request"
        if facts.pr_state == "OPEN":
            return "the pull request is open"
        if not facts.has_remote_branch:
            return "the branch was never pushed to origin"
        if facts.commits_ahead:
            return f"the branch has {facts.commits_ahead} commit(s) that are not on origin"
        return None


def landing_named(name: str | None) -> Landing:
    return {None: PrLanding, "pr": PrLanding, "local": LocalLanding}[name]()


def is_default_branch(branch: str, origin_head: str | None) -> bool:
    if origin_head:
        return branch == origin_head
    return branch in {"main", "master"}


def next_id(existing: Iterable[str], prefix: str) -> str:
    numbers = [int(m.group(2)) for i in existing if (m := ID.match(i)) and m.group(1) == prefix]
    return f"{prefix}{max(numbers, default=0) + 1:02d}"


def tier_floor(paths: Iterable[str], owned: Iterable[str], match: Callable[[str, str], bool]) -> str:
    globs = list(owned)
    return "high" if any(match(g, p) for p in paths for g in globs) else "low"


@dataclass
class Transition:
    state: dict[str, Any]
    summarize: bool


def profile(state: dict[str, Any]) -> str:
    return state.get("profile") or "full"


def profile_states(name: str) -> set[str]:
    table = PROFILE_TRANSITIONS[name]
    return {s for s, _ in table} | {t for t, _ in table.values() if t != RETURN}


def return_to(state: dict[str, Any]) -> str | None:
    stack = state.get("return_stack") or []
    return stack[-1] if stack else None


def resolve_guard(state: dict[str, Any], guard: str, files: Iterable[TaskFile]) -> str:
    if guard != FINISHED:
        return guard
    current = state.get("state")
    if current == "implement":
        return "next_step" if any(f.todo_steps() for f in files) else "done"
    forward = FORWARD[profile(state)]
    if current not in forward:
        raise TransitionError(f"guard 'finished' does not apply to {current!r}; name the guard")
    return "return" if return_to(state) else forward[current]


def first_todo_step(files: Iterable[TaskFile]) -> int | None:
    steps = [n for f in files for n in f.todo_steps()]
    return min(steps) if steps else None


def live_write_stop(state: dict[str, Any], plan: dict[str, Any], step: int | None) -> dict[str, Any] | None:
    if profile(state) != "lean":
        return None
    for s in plan.get("steps") or []:
        mark = s.get("live_write")
        if s.get("n") == step and mark:
            return {"n": step, "title": s.get("title"), "system": mark.get("system"), "writes": mark.get("writes")}
    return None


def transition(state: dict[str, Any], guard: str) -> Transition:
    current = state["state"]
    table = PROFILE_TRANSITIONS[profile(state)]
    try:
        target, push = table[(current, guard)]
    except KeyError:
        allowed = sorted(g for s, g in table if s == current)
        raise TransitionError(f"no guard {guard!r} from {current!r}; allowed: {', '.join(allowed)}") from None
    if guard == "carried" and state.get("tier") != "low":
        raise TransitionError("findings are carried to the wrap only at the low tier")
    stack = list(state.get("return_stack") or [])
    if target == RETURN:
        if not stack:
            raise TransitionError(f"guard 'return' from {current!r} needs a non-empty return_stack")
        target = stack.pop()
    elif push:
        stack.append(push)
    if guard == "approach_changed":
        stack = []
    new = {**state, "return_stack": stack, "state": target}
    new["steps_since_gate"] = steps_after(state, guard)
    new["log"] = [*state.get("log", []), {"from": current, "guard": guard, "to": target}]
    limit = STEPS_BEFORE_SUMMARY[profile(state)]
    return Transition(new, summarize=limit is not None and new["steps_since_gate"] >= limit)


def set_field(state: dict[str, Any], name: str, value: str | None) -> dict[str, Any]:
    if name not in SETTABLE:
        raise TransitionError(f"cannot set {name!r}; settable: {', '.join(SETTABLE)}")
    allowed = SETTABLE[name]
    if allowed is not None and value not in allowed:
        raise TransitionError(f"{name} must be one of {', '.join(allowed)}")
    return {**state, name: value}


def steps_after(state: dict[str, Any], guard: str) -> int:
    count = state.get("steps_since_gate", 0)
    if guard == "next_step":
        return count + 1
    if guard in ("gate", "summarized"):
        return 0
    return count


def record_baseline(plan: dict[str, Any], results: dict[int, bool]) -> dict[str, Any]:
    steps = []
    for step in plan.get("steps") or []:
        kind = step.get("check", {}).get("kind")
        baseline = step.get("baseline")
        if step["n"] in results:
            baseline = "pass" if results[step["n"]] else "fail"
        elif kind == "new_test":
            baseline = "new"
        elif kind == "planned":
            baseline = "planned"
        steps.append({**step, "baseline": baseline})
    return {**plan, "steps": steps}


@dataclass
class TaskFile(ABC):
    data: Any

    @abstractmethod
    def defined_ids(self) -> set[str]: ...

    @abstractmethod
    def problems(self, known: set[str], questions: dict[str, str]) -> list[str]: ...

    def questions(self) -> dict[str, str]:
        return {}

    def exit_problems(self, state: dict[str, Any], guard: str) -> list[str]:
        return []

    def todo_steps(self) -> list[int]:
        return []


@dataclass
class Brief(TaskFile):
    data: str

    def acceptance(self) -> set[str]:
        return {m.group(1) for line in self.data.splitlines() if (m := ACCEPTANCE_LINE.match(line))}

    def questions(self) -> dict[str, str]:
        return {m.group(1): m.group(2) for line in self.data.splitlines() if (m := QUESTION_LINE.match(line))}

    def defined_ids(self) -> set[str]:
        return self.acceptance() | set(self.questions())

    def problems(self, known: set[str], questions: dict[str, str]) -> list[str]:
        found = [f"brief.md: {q} has status {s!r}" for q, s in self.questions().items() if s not in QUESTION_STATUSES]
        lines = self.data.splitlines()
        found += [f"brief.md: malformed ID line: {line}" for line in lines if re.match(r"^- [AQ]\d", line) and not (ACCEPTANCE_LINE.match(line) or QUESTION_LINE.match(line))]
        return found

    def exit_problems(self, state: dict[str, Any], guard: str) -> list[str]:
        if (state.get("state"), guard) != ("requirements", "ready"):
            return []
        return [f"brief.md: {q} is still open" for q, s in self.questions().items() if s == "open"]


@dataclass
class Decisions(TaskFile):
    data: list[dict[str, Any]] = field(default_factory=list)

    def defined_ids(self) -> set[str]:
        return {d.get("id") for d in self.data}

    def problems(self, known: set[str], questions: dict[str, str]) -> list[str]:
        found = duplicates("decisions.yaml", [d.get("id") for d in self.data])
        for d in self.data:
            name = f"decisions.yaml: {d.get('id')}"
            if d.get("status") not in DECISION_STATUSES:
                found.append(f"{name} has status {d.get('status')!r}")
            if "reverse_cost" in d and d["reverse_cost"] not in REVERSE_COSTS:
                found.append(f"{name} has reverse_cost {d['reverse_cost']!r}")
            for cited in d.get("serves", []):
                if cited not in known:
                    found.append(f"{name} serves unknown {cited}")
                elif d.get("status") == "agreed" and questions.get(cited) == "open":
                    found.append(f"{name} is agreed but serves open question {cited}")
        return found

    def costly_unseen(self, shown: list[str]) -> list[dict[str, Any]]:
        return [
            d
            for d in self.data
            if d.get("status") == "delegated" and (d.get("reverse_cost") == "high" or d.get("owned")) and d.get("id") not in shown
        ]

    def exit_problems(self, state: dict[str, Any], guard: str) -> list[str]:
        if state.get("state") != "design" or guard not in ("decided", "return"):
            return []
        return [f"decisions.yaml: {d.get('id')} is still proposed" for d in self.data if d.get("status") == "proposed"]


@dataclass
class Plan(TaskFile):
    data: dict[str, Any] = field(default_factory=dict)

    def defined_ids(self) -> set[str]:
        return set()

    def problems(self, known: set[str], questions: dict[str, str]) -> list[str]:
        steps = self.data.get("steps") or []
        found = duplicates("plan.yaml step", [s.get("n") for s in steps])
        for s in steps:
            name = f"plan.yaml: step {s.get('n')}"
            if type(s.get("n")) is not int:
                found.append(f"{name} has a step number that is not an integer")
            cited = s.get("acceptance", [])
            if not cited and not s.get("acceptance_none"):
                found.append(f"{name} cites no acceptance ID and gives no acceptance_none reason")
            found += [f"{name} cites unknown {a}" for a in cited if a not in known]
            found += [f"{name} cites open question {a}" for a in cited if questions.get(a) == "open"]
            found += [f"{name} cites unknown {d}" for d in s.get("decisions", []) if d not in known]
            found += [f"{name} scope_edits cites unknown {e.get('decision')}" for e in s.get("scope_edits") or [] if e.get("decision") not in known]
            check = s.get("check", {})
            if check.get("kind") not in CHECK_KINDS:
                found.append(f"{name} has check kind {check.get('kind')!r}")
            elif check.get("kind") in ("command", "planned") and not check.get("run"):
                found.append(f"{name} has a {check['kind']} check with no run command")
            elif check.get("kind") == "none" and not check.get("reason"):
                found.append(f"{name} has check kind 'none' with no reason")
            mark = s.get("live_write")
            if mark is not None and not (mark.get("system") and mark.get("writes")):
                found.append(f"{name} has a live_write mark with no system/writes")
            if s.get("baseline") not in (None, *BASELINES):
                found.append(f"{name} has baseline {s.get('baseline')!r}")
            if s.get("status", "todo") not in STEP_STATUSES:
                found.append(f"{name} has status {s.get('status')!r}")
            elif s.get("status") == "done" and not s.get("commit") and not s.get("no_commit"):
                found.append(f"{name} is done but records no commit")
        return found

    def todo_steps(self) -> list[int]:
        steps = self.data.get("steps") or []
        return [s["n"] for s in steps if type(s.get("n")) is int and s.get("status", "todo") == "todo"]

    def exit_problems(self, state: dict[str, Any], guard: str) -> list[str]:
        if state.get("state") != "implement" or guard not in ("next_step", "done") or state.get("step") is None:
            return []
        step = next((s for s in self.data.get("steps") or [] if s.get("n") == state["step"]), None)
        if step is None:
            return [f"plan.yaml: step {state['step']} is missing; restore it or ask the user"]
        if step.get("status") != "done":
            return [f"plan.yaml: step {state['step']} is not marked done; set its status and commit"]
        if "scope_edits" not in step:
            return [f"plan.yaml: step {state['step']} has no scope_edits; list each edit outside its scope, or write []"]
        return []

    def step(self, n: int) -> dict[str, Any] | None:
        return next((s for s in self.data.get("steps") or [] if s.get("n") == n), None)

    def scope_problems(self, n: int, changed: list[str]) -> list[str]:
        step = self.step(n) or {}
        allowed = {*step.get("files", []), *(e.get("file") for e in step.get("scope_edits") or [])}
        return [f"plan.yaml: step {n} changed {f}, which is in neither files nor scope_edits" for f in changed if f not in allowed]


@dataclass
class Review(TaskFile):
    data: dict[str, Any] = field(default_factory=dict)

    def defined_ids(self) -> set[str]:
        return set(self.finding_ids())

    def finding_ids(self) -> list[str]:
        return [f.get("id") for r in self.data.get("rounds") or [] for f in r.get("findings") or []]

    def problems(self, known: set[str], questions: dict[str, str]) -> list[str]:
        ids = self.finding_ids()
        return duplicates("review.yaml", ids)


@dataclass
class State(TaskFile):
    data: dict[str, Any] = field(default_factory=dict)

    def defined_ids(self) -> set[str]:
        return set()

    def problems(self, known: set[str], questions: dict[str, str]) -> list[str]:
        found = []
        for name, allowed in (
            ("state", (None, *STATES)),
            ("kind", (None, *KINDS)),
            ("tier", (None, *TIERS)),
            ("profile", (None, *PROFILES)),
            ("reviewer", (None, *REVIEWERS)),
            ("landing", (None, *LANDINGS)),
            ("deck", (None, *DECK_MODES)),
            ("notify", (None, *NOTIFY_LEVELS)),
        ):
            if self.data.get(name) not in allowed:
                found.append(f"state.yaml: {name} is {self.data.get(name)!r}")
        current = self.data.get("state")
        if self.data.get("profile") in PROFILES and current in STATES and current not in profile_states(profile(self.data)):
            found.append(f"state.yaml: state {current!r} is not in the {self.data['profile']} profile")
        found += [f"state.yaml: return_stack holds {s!r}" for s in self.data.get("return_stack") or [] if s not in STATES]
        waiting = self.data.get("waiting_on")
        if waiting and questions.get(waiting) != "open":
            found.append(f"state.yaml: waiting_on {waiting} is not an open question")
        return found

    def exit_problems(self, state: dict[str, Any], guard: str) -> list[str]:
        if (state.get("state"), guard) == ("design", "decided") and return_to(state):
            return [f"state.yaml: return_stack is not empty; use 'return' to go back to {return_to(state)}"]
        if state.get("state") != "wrap":
            return []
        lands_locally = state.get("landing") == "local"
        if lands_locally:
            if guard == "agent_review":
                return ["state.yaml: landing is local, so no PR is open for an agent to review; use 'done'"]
            return []
        agent_reviews = state.get("reviewer") == "agent"
        prs_open = bool(state.get("prs"))
        if guard == "done" and agent_reviews:
            return ["state.yaml: reviewer is agent; open the PRs and use 'agent_review', or set reviewer to human"]
        if guard == "agent_review" and not agent_reviews:
            return ["state.yaml: reviewer is not agent; use 'done'"]
        if guard == "agent_review" and not prs_open:
            return ["state.yaml: no PR is open, so an agent cannot review it; use 'done'"]
        return []


def duplicates(where: str, ids: list[Any]) -> list[str]:
    return [f"{where}: duplicate {i}" for i in sorted({i for i in ids if ids.count(i) > 1}, key=str)]


def validate(files: Iterable[TaskFile]) -> list[str]:
    files = list(files)
    known = set().union(*(f.defined_ids() for f in files))
    questions = {q: s for f in files for q, s in f.questions().items()}
    return [p for f in files for p in f.problems(known, questions)]


def embedded_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str).replace("<", "\\u003c")


def exit_problems(files: Iterable[TaskFile], state: dict[str, Any], guard: str) -> list[str]:
    return [p for f in files for p in f.exit_problems(state, guard)]


def ranked_decisions(decisions: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    rank = {cost: i for i, cost in enumerate(REVERSE_COSTS)}
    delegated = [d for d in decisions if d.get("status") == "delegated"]
    return sorted(delegated, key=lambda d: rank.get(d.get("reverse_cost"), len(REVERSE_COSTS)))


def status_slide(state: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    steps = [
        {"n": s.get("n"), "title": s.get("title", ""), "status": s.get("status", "todo"), "commit": s.get("commit")}
        for s in plan.get("steps") or []
    ]
    return {
        "kind": "status",
        "state": state.get("state"),
        "profile": profile(state),
        "tier": state.get("tier"),
        "task_kind": state.get("kind"),
        "waiting_on": state.get("waiting_on"),
        "step": state.get("step"),
        "steps": steps,
        "log": (state.get("log") or [])[-LOG_ON_STATUS:],
        "prs": state.get("prs") or [],
        "repos": [{"path": r.get("path"), "branch": r.get("branch")} for r in state.get("repos") or []],
    }


def decisions_slide(decisions: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    ranked = ranked_decisions(decisions)
    return {"kind": "decisions", "items": ranked} if ranked else None


def slide_rank(slide: dict[str, Any]) -> int:
    kind = slide.get("kind")
    return SLIDE_ORDER.index(kind) if kind in SLIDE_ORDER else len(SLIDE_ORDER)


def build_deck(
    content: dict[str, Any], state: dict[str, Any], plan: dict[str, Any], decisions: Iterable[dict[str, Any]], now: str
) -> dict[str, Any]:
    written = [s for s in content.get("slides") or [] if s.get("kind") not in GENERATED_SLIDES]
    generated = [status_slide(state, plan), decisions_slide(decisions), {"kind": "notes"}]
    slides = sorted([*written, *(s for s in generated if s)], key=slide_rank)
    return {**content, "title": content.get("title") or state.get("key"), "generated_at": now, "slides": slides}
