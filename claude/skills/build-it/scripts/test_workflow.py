import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

import workflow
from workflow import Brief, Decisions, Plan, Review, State, TransitionError

BI = Path(__file__).resolve().parent / "bi.py"
CLAUDE_DIR = BI.parents[3]

BRIEF = """# Task

## Acceptance
- A01: export runs nightly
- A02: export skips archived rows

## Open questions
- Q01 [open]: should deleted rows export?
- Q02 [resolved]: which bucket?
- Q03 [accepted]: nightly means 02:00 UTC
"""


def step(n: int = 1, **overrides):
    return {"n": n, "acceptance": ["A01"], "decisions": [], "check": {"kind": "command", "run": "true"}, **overrides}


@pytest.mark.parametrize(
    ("ticket", "repo", "branch", "expected"),
    [
        ("PROG-1013", "platform", "PROG-1013/port-metrics", "PROG-1013"),
        (None, "platform", "PROG-1013/port-metrics", "platform_PROG-1013_port-metrics"),
        (None, ".config", "main", "config_main"),
        (None, "api", "a/b/c", "api_a_b_c"),
    ],
)
def test_derive_key(ticket, repo, branch, expected):
    assert workflow.derive_key(ticket, repo, branch) == expected


@pytest.mark.parametrize(
    ("existing", "prefix", "expected"),
    [
        ([], "A", "A01"),
        (["A01", "A02", "D07"], "A", "A03"),
        (["A01", "A03"], "A", "A04"),
        (["A01", "D07"], "D", "D08"),
        (["A09"], "A", "A10"),
        (["A99"], "A", "A100"),
        (["Q01"], "F", "F01"),
    ],
)
def test_next_id(existing, prefix, expected):
    assert workflow.next_id(existing, prefix) == expected


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["src/app.py"], "low"),
        (["src/app.py", "infra/terraform/main.tf"], "high"),
        (["db/migrations/0001.py"], "high"),
        ([], "low"),
    ],
)
def test_tier_floor(paths, expected):
    sys.path.insert(0, str(CLAUDE_DIR / "hooks"))
    from code_checks import glob_match

    assert workflow.tier_floor(paths, workflow.DEFAULT_OWNED_PATHS, glob_match) == expected


@pytest.mark.parametrize(
    ("profile", "source", "guard"), [(p, s, g) for p, table in workflow.PROFILE_TRANSITIONS.items() for s, g in table]
)
def test_every_transition_lands_in_a_state_of_its_profile(profile, source, guard):
    state = {"state": source, "profile": profile, "return_stack": ["design"], "tier": "low", "steps_since_gate": 0}
    result = workflow.transition(state, guard)
    assert result.state["state"] in workflow.profile_states(profile)
    assert result.state["log"][-1] == {"from": source, "guard": guard, "to": result.state["state"]}


@pytest.mark.parametrize(
    ("source", "guard", "stack", "expected_state", "expected_stack"),
    [
        ("design", "new_criterion", [], "requirements", ["design"]),
        ("requirements", "return", ["design"], "design", []),
        ("design", "gap", [], "orient", ["design"]),
        ("orient", "return", ["design"], "design", []),
        ("implement", "gate", [], "design", ["implement"]),
        ("design", "return", ["implement"], "implement", []),
        ("design", "new_criterion", ["implement"], "requirements", ["implement", "design"]),
        ("requirements", "return", ["implement", "design"], "design", ["implement"]),
        ("design", "gap", ["implement"], "orient", ["implement", "design"]),
        ("design", "approach_changed", ["implement"], "direct", []),
        ("direct", "new_decision", [], "design", []),
        ("requirements", "ready", [], "orient", []),
    ],
)
def test_return_stack(source, guard, stack, expected_state, expected_stack):
    result = workflow.transition({"state": source, "return_stack": stack}, guard)
    assert (result.state["state"], result.state["return_stack"]) == (expected_state, expected_stack)


@pytest.mark.parametrize(
    ("source", "guard", "expected"),
    [
        ("requirements", "ready", "plan"),
        ("design", "decided", "plan"),
        ("design", "approach_changed", "plan"),
        ("implement", "contradicts", "plan"),
        ("fix", "fixed", "wrap"),
    ],
)
def test_lean_skips_orient_direct_and_the_second_review(source, guard, expected):
    assert workflow.transition({"state": source, "profile": "lean"}, guard).state["state"] == expected


@pytest.mark.parametrize(
    ("guard", "expected"),
    [("clean", "wrap"), ("survives", "fix"), ("approach", "direct")],
)
def test_full_fix_round_goes_back_to_direct_only_for_the_approach(guard, expected):
    assert workflow.transition({"state": "fix"}, guard).state["state"] == expected


@pytest.mark.parametrize(
    ("source", "guard"),
    [
        ("design", "gap"),
        ("plan", "contradicts"),
        ("fix", "clean"),
        ("fix", "survives"),
        ("fix", "approach"),
        ("implement", "summarized"),
    ],
)
def test_lean_rejects_guards_into_skipped_states(source, guard):
    with pytest.raises(TransitionError, match="no guard"):
        workflow.transition({"state": source, "profile": "lean"}, guard)


@pytest.mark.parametrize(("profile", "skipped"), [("full", set()), ("lean", {"orient", "direct"})])
def test_profile_states(profile, skipped):
    assert workflow.profile_states(profile) == set(workflow.STATES) - skipped


def test_nested_return_comes_back_to_implement():
    path = [("implement", "gate"), ("design", "new_criterion"), ("requirements", "return"), ("design", "return")]
    state = {"state": "implement", "return_stack": []}
    for source, guard in path:
        assert state["state"] == source
        state = workflow.transition(state, guard).state
    assert (state["state"], state["return_stack"]) == ("implement", [])


@pytest.mark.parametrize(("stack", "expected"), [([], None), (["implement"], "implement"), (["implement", "design"], "design")])
def test_return_to_is_the_top_of_the_stack(stack, expected):
    assert workflow.return_to({"return_stack": stack}) == expected


@pytest.mark.parametrize(
    ("state", "guard", "message"),
    [
        ({"state": "orient"}, "approved", "no guard 'approved' from 'orient'"),
        ({"state": "requirements", "return_stack": []}, "return", "needs a non-empty return_stack"),
        ({"state": "review", "tier": "standard"}, "carried", "only at the low tier"),
        ({"state": "done"}, "next_step", "no guard"),
    ],
)
def test_transition_rejects(state, guard, message):
    with pytest.raises(TransitionError, match=message):
        workflow.transition(state, guard)


@pytest.mark.parametrize(
    ("count", "guard", "expected_count", "summarize"),
    [
        (0, "next_step", 1, False),
        (4, "next_step", 5, True),
        (5, "summarized", 0, False),
        (3, "gate", 0, False),
        (3, "done", 3, False),
    ],
)
def test_steps_since_gate(count, guard, expected_count, summarize):
    result = workflow.transition({"state": "implement", "steps_since_gate": count}, guard)
    assert (result.state["steps_since_gate"], result.summarize) == (expected_count, summarize)


@pytest.mark.parametrize("count", [4, 5, 20])
def test_lean_never_pauses_for_a_summary(count):
    result = workflow.transition({"state": "implement", "profile": "lean", "steps_since_gate": count}, "next_step")
    assert (result.state["steps_since_gate"], result.summarize) == (count + 1, False)


def test_record_baseline():
    plan = {
        "steps": [
            step(1),
            step(2, check={"kind": "command", "run": "false"}),
            step(3, check={"kind": "new_test", "name": "t"}),
            step(4, check={"kind": "planned", "run": "make smoke"}),
            step(5, check={"kind": "none", "reason": "docs only"}),
        ]
    }
    result = workflow.record_baseline(plan, {1: True, 2: False})
    assert [s["baseline"] for s in result["steps"]] == ["pass", "fail", "new", "planned", None]


def test_brief_ids():
    brief = Brief(BRIEF)
    assert brief.defined_ids() == {"A01", "A02", "Q01", "Q02", "Q03"}
    assert brief.questions() == {"Q01": "open", "Q02": "resolved", "Q03": "accepted"}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([Brief(BRIEF)], []),
        ([Brief("- Q03 [maybe]: x")], ["brief.md: Q03 has status 'maybe'"]),
        ([Brief("- A1: too short")], ["brief.md: malformed ID line: - A1: too short"]),
        ([Brief("- Q04: no status")], ["brief.md: malformed ID line: - Q04: no status"]),
    ],
)
def test_brief_problems(files, expected):
    assert workflow.validate(files) == expected


@pytest.mark.parametrize("status", workflow.DECISION_STATUSES)
def test_every_decision_status_may_serve_a_criterion(status):
    files = [Brief(BRIEF), Decisions([{"id": "D01", "status": status, "serves": ["A01"]}])]
    assert workflow.validate(files) == []


@pytest.mark.parametrize(
    ("decisions", "expected"),
    [
        ([{"id": "D01", "status": "proposed", "serves": ["Q01"]}], []),
        ([{"id": "D01", "status": "delegated", "serves": ["Q01"]}], []),
        ([{"id": "D01", "status": "agreed", "serves": ["Q01"]}], ["decisions.yaml: D01 is agreed but serves open question Q01"]),
        ([{"id": "D01", "status": "agreed", "serves": ["Q02"]}], []),
        ([{"id": "D01", "status": "agreed", "serves": ["Q03"]}], []),
        ([{"id": "D01", "status": "agreed", "serves": ["A09"]}], ["decisions.yaml: D01 serves unknown A09"]),
        ([{"id": "D01", "status": "owner", "serves": []}], ["decisions.yaml: D01 has status 'owner'"]),
        ([{"id": "D01", "status": "agreed"}, {"id": "D01", "status": "agreed"}], ["decisions.yaml: duplicate D01"]),
        ([{"id": "D01", "status": "agreed", "serves": []}], []),
        *[([{"id": "D01", "status": "delegated", "reverse_cost": cost}], []) for cost in workflow.REVERSE_COSTS],
        ([{"id": "D01", "status": "delegated", "reverse_cost": "huge"}], ["decisions.yaml: D01 has reverse_cost 'huge'"]),
    ],
)
def test_decision_problems(decisions, expected):
    assert workflow.validate([Brief(BRIEF), Decisions(decisions)]) == expected


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ([step()], []),
        ([step(acceptance=[], acceptance_none="pure rename")], []),
        ([step(acceptance=[])], ["plan.yaml: step 1 cites no acceptance ID and gives no acceptance_none reason"]),
        ([step(acceptance=["A09"])], ["plan.yaml: step 1 cites unknown A09"]),
        ([step(acceptance=["Q01"])], ["plan.yaml: step 1 cites open question Q01"]),
        ([step(acceptance=["Q02"])], []),
        ([step(decisions=["D01"])], ["plan.yaml: step 1 cites unknown D01"]),
        ([step(check={"kind": "maybe"})], ["plan.yaml: step 1 has check kind 'maybe'"]),
        ([step(check={"kind": "command"})], ["plan.yaml: step 1 has a command check with no run command"]),
        ([step(check={"kind": "planned"})], ["plan.yaml: step 1 has a planned check with no run command"]),
        ([step(check={"kind": "none"})], ["plan.yaml: step 1 has check kind 'none' with no reason"]),
        ([step(check={"kind": "new_test", "name": "t"})], []),
        ([step(live_write={"system": "Jira", "writes": "a comment"})], []),
        ([step(live_write={"system": "Jira"})], ["plan.yaml: step 1 has a live_write mark with no system/writes"]),
        ([step(live_write={"writes": "a comment"})], ["plan.yaml: step 1 has a live_write mark with no system/writes"]),
        ([step(live_write={})], ["plan.yaml: step 1 has a live_write mark with no system/writes"]),
        ([step(baseline="green")], ["plan.yaml: step 1 has baseline 'green'"]),
        ([step(scope_edits=[])], []),
        ([step(scope_edits=[{"file": "a.py", "decision": "D07"}])], ["plan.yaml: step 1 scope_edits cites unknown D07"]),
        ([step(1), step(1)], ["plan.yaml step: duplicate 1"]),
        ([step("2a")], ["plan.yaml: step 2a has a step number that is not an integer"]),
    ],
)
def test_plan_problems(steps, expected):
    assert workflow.validate([Brief(BRIEF), Plan({"steps": steps})]) == expected


def test_scope_edit_may_cite_a_known_decision():
    plan = Plan({"steps": [step(scope_edits=[{"file": "a.py", "decision": "D01"}])]})
    assert workflow.validate([Brief(BRIEF), Decisions([decision("D01")]), plan]) == []


def test_review_duplicate_findings():
    review = Review({"rounds": [{"findings": [{"id": "F01"}]}, {"findings": [{"id": "F01"}]}]})
    assert workflow.validate([review]) == ["review.yaml: duplicate F01"]


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ({"state": "plan", "kind": "bug", "tier": "high"}, []),
        ({"state": "intake"}, ["state.yaml: state is 'intake'"]),
        ({"state": None, "prs": [{"number": 12}]}, []),
        ({"state": "plan", "return_stack": ["implement", "nowhere"]}, ["state.yaml: return_stack holds 'nowhere'"]),
        ({"state": "plan", "kind": "chore"}, ["state.yaml: kind is 'chore'"]),
        ({"state": "plan", "tier": "medium"}, ["state.yaml: tier is 'medium'"]),
        ({"state": "design", "waiting_on": "Q01"}, []),
        ({"state": "design", "waiting_on": "Q02"}, ["state.yaml: waiting_on Q02 is not an open question"]),
        ({"state": "design", "waiting_on": "Q09"}, ["state.yaml: waiting_on Q09 is not an open question"]),
        ({"state": "orient", "profile": "full"}, []),
        ({"state": "plan", "profile": "lean"}, []),
        ({"state": "orient", "profile": "lean"}, ["state.yaml: state 'orient' is not in the lean profile"]),
        ({"state": "direct", "profile": "lean"}, ["state.yaml: state 'direct' is not in the lean profile"]),
        ({"state": "plan", "profile": "quick"}, ["state.yaml: profile is 'quick'"]),
        ({"state": "pr_review", "reviewer": "agent"}, []),
        ({"state": "plan", "reviewer": "bot"}, ["state.yaml: reviewer is 'bot'"]),
        *[({"state": "plan", "landing": name}, []) for name in workflow.LANDINGS],
        ({"state": "plan", "landing": "ship"}, ["state.yaml: landing is 'ship'"]),
        *[({"state": "plan", "deck": mode}, []) for mode in workflow.DECK_MODES],
        *[({"state": "plan", "notify": level}, []) for level in workflow.NOTIFY_LEVELS],
        ({"state": "plan", "deck": "maybe"}, ["state.yaml: deck is 'maybe'"]),
        ({"state": "plan", "notify": "loud"}, ["state.yaml: notify is 'loud'"]),
    ],
)
def test_state_problems(state, expected):
    assert workflow.validate([Brief(BRIEF), State(state)]) == expected


def test_deleting_a_cited_criterion_fails():
    brief_without_a02 = BRIEF.replace("- A02: export skips archived rows\n", "")
    files = [Brief(brief_without_a02), Plan({"steps": [step(acceptance=["A02"])]})]
    assert workflow.validate(files) == ["plan.yaml: step 1 cites unknown A02"]


def clone_with_origin(tmp_path: Path, name: str = "platform") -> Path:
    origin = tmp_path / "origins" / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    path = tmp_path / name
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    git_run(path, "remote", "add", "origin", str(origin))
    git_run(path, "commit", "-qm", "base", "--allow-empty")
    git_run(path, "push", "-q", "origin", "main")
    git_run(path, "remote", "set-head", "origin", "main")
    return path


def advance_origin(tmp_path: Path, repo: Path, name: str = "new.txt") -> str:
    origin = git_run(repo, "remote", "get-url", "origin")
    other = tmp_path / "elsewhere" / repo.name
    subprocess.run(["git", "clone", "-q", origin, str(other)], check=True)
    (other / name).write_text("x")
    git_run(other, "add", name)
    git_run(other, "commit", "-qm", "advance")
    git_run(other, "push", "-q", "origin", "main")
    return git_run(other, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    return clone_with_origin(tmp_path)


@pytest.fixture(autouse=True)
def worktree_root(tmp_path, monkeypatch):
    root = tmp_path / "worktrees"
    monkeypatch.setenv("BI_WORKTREE_ROOT", str(root))
    return root


def bi(work_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "BI_WORK_ROOT": str(work_root)}
    return subprocess.run([sys.executable, str(BI), *args], capture_output=True, text=True, env=env)


TASK_BRANCH = "PROG-1013/port-metrics"


def bi_init(work_root: Path, repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return bi(work_root, "init", "--repo", str(repo), "--worktree", TASK_BRANCH, *args)


def test_cli_round_trip(tmp_path, repo):
    work = tmp_path / "work"
    init = bi_init(work, repo, "--kind", "feature")
    assert init.returncode == 0, init.stderr
    key = json.loads(init.stdout)["key"]
    assert key == "platform_PROG-1013_port-metrics"
    task = work / key
    assert sorted(p.name for p in task.iterdir()) == sorted(p.name for p in (BI.parent.parent / "templates").iterdir())
    assert bi(work, "validate", key).stdout.strip() == "ok"
    assert bi(work, "next-id", key, "A").stdout.strip() == "A01"
    (task / "brief.md").write_text(BRIEF)
    assert bi(work, "next-id", key, "A").stdout.strip() == "A03"

    open_question = bi(work, "transition", key, "finished")
    assert open_question.returncode == 1 and "Q01 is still open" in open_question.stderr
    (task / "brief.md").write_text(BRIEF.replace("Q01 [open]", "Q01 [resolved]"))
    moved = bi(work, "transition", key, "finished")
    assert json.loads(moved.stdout) == {"guard": "ready", "state": "orient", "return_to": None, "step": None, "live_write": None, "decisions": [], "summarize": False}
    (task / "brief.md").write_text(BRIEF)
    state = yaml.safe_load((task / "state.yaml").read_text())
    worktree = tmp_path / "worktrees" / key
    assert state["repos"] == [{"path": str(worktree.resolve()), "branch": "PROG-1013/port-metrics", "base": "origin/main"}]

    (task / "decisions.yaml").write_text(yaml.safe_dump([{"id": "D01", "status": "agreed", "serves": ["Q01"]}]))
    blocked = bi(work, "transition", key, "understood")
    assert blocked.returncode == 1
    assert "D01 is agreed but serves open question Q01" in blocked.stderr

    assert bi_init(work, repo).returncode == 1


def test_cli_baseline(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    plan = {"steps": [step(1, check={"kind": "command", "run": "true", "cwd": str(repo)}), step(2, check={"kind": "command", "run": "false", "cwd": str(repo)})]}
    (work / key / "plan.yaml").write_text(yaml.safe_dump(plan))
    bi(work, "baseline", key)
    steps = yaml.safe_load((work / key / "plan.yaml").read_text())["steps"]
    assert [s["baseline"] for s in steps] == ["pass", "fail"]


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        *[("kind", kind, None) for kind in workflow.KINDS],
        *[("tier", tier, None) for tier in workflow.TIERS],
        *[("profile", name, None) for name in workflow.PROFILES],
        *[("reviewer", name, None) for name in workflow.REVIEWERS],
        *[("deck", mode, None) for mode in workflow.DECK_MODES],
        *[("notify", level, None) for level in workflow.NOTIFY_LEVELS],
        ("deck_url", "https://claude.ai/artifact/abc", None),
        ("deck", "maybe", "deck must be one of"),
        ("notify", "loud", "notify must be one of"),
        ("reviewer", "bot", "reviewer must be one of"),
        *[("landing", name, None) for name in workflow.LANDINGS],
        ("landing", "ship", "landing must be one of"),
        ("profile", "quick", "profile must be one of"),
        ("waiting_on", "Q01", None),
        ("waiting_on", None, None),
        ("kind", "chore", "kind must be one of"),
        ("tier", "medium", "tier must be one of"),
        ("state", "wrap", "cannot set 'state'"),
    ],
)
def test_set_field(name, value, error):
    if error:
        with pytest.raises(TransitionError, match=error):
            workflow.set_field({"state": "plan"}, name, value)
    else:
        assert workflow.set_field({"state": "plan"}, name, value)[name] == value


MARK = {"system": "GitHub", "writes": "label changes"}


@pytest.mark.parametrize("profile_name", [None, "full", "lean"])
@pytest.mark.parametrize("marked", [True, False])
def test_live_write_stop(profile_name, marked):
    plan = {"steps": [step(1), step(2, title="Relabel", **({"live_write": MARK} if marked else {}))]}
    result = workflow.live_write_stop({"profile": profile_name}, plan, 2)
    expected = {"n": 2, "title": "Relabel", **MARK} if marked and profile_name == "lean" else None
    assert result == expected
    assert workflow.live_write_stop({"profile": profile_name}, plan, 1) is None
    assert workflow.live_write_stop({"profile": profile_name}, plan, None) is None


@pytest.mark.parametrize("profile_name", ["full", "lean"])
def test_cli_records_the_live_write_stop(tmp_path, repo, profile_name):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo, "--profile", profile_name).stdout)["key"]
    task = work / key
    steps = [step(n, title=f"Step {n}", **({"live_write": MARK} if n == 2 else {})) for n in (1, 2, 3)]
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": steps}))
    state = yaml.safe_load((task / "state.yaml").read_text())
    (task / "state.yaml").write_text(yaml.safe_dump({**state, "state": "plan"}))
    (task / "brief.md").write_text(BRIEF.replace("Q01 [open]", "Q01 [resolved]"))
    first = json.loads(bi(work, "transition", key, "approved").stdout)
    seen = [(first["step"], first["live_write"])]
    for n in (1, 2, 3):
        plan = yaml.safe_load((task / "plan.yaml").read_text())
        plan["steps"][n - 1].update(status="done", commit=commit_file(repo, f"s{n}.py"), files=[f"s{n}.py"], scope_edits=[])
        (task / "plan.yaml").write_text(yaml.safe_dump(plan))
        result = bi(work, "transition", key, "finished")
        assert result.returncode == 0, result.stderr
        out = json.loads(result.stdout)
        seen.append((out["step"], out["live_write"]))
    expected = {"n": 2, "title": "Step 2", **MARK} if profile_name == "lean" else None
    assert seen == [(1, None), (2, expected), (3, None), (None, None)]
    assert yaml.safe_load((task / "state.yaml").read_text())["live_write"] is None


def test_cli_init_sets_the_profile(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo, "--profile", "lean").stdout)["key"]
    assert yaml.safe_load((work / key / "state.yaml").read_text())["profile"] == "lean"
    assert json.loads(bi(work, "transition", key, "finished").stdout)["state"] == "plan"


@pytest.mark.parametrize(
    ("profile_file", "expected"),
    [(None, None), ({"owned_paths": ["x"]}, None), ({"landing": "local"}, "local")],
)
def test_cli_init_copies_the_landing(tmp_path, repo, profile_file, expected):
    if profile_file is not None:
        (repo / ".claude").mkdir()
        (repo / ".claude" / "repo-profile.local.json").write_text(json.dumps(profile_file))
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    state = yaml.safe_load((work / key / "state.yaml").read_text())
    assert "landing" in state and state["landing"] == expected


def test_cli_set(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    (work / key / "brief.md").write_text(BRIEF)
    assert bi(work, "set", key, "tier", "high").returncode == 0
    assert bi(work, "set", key, "waiting_on", "Q02").returncode == 1
    assert yaml.safe_load((work / key / "state.yaml").read_text())["waiting_on"] is None
    assert bi(work, "set", key, "waiting_on", "Q01").returncode == 0
    state = yaml.safe_load((work / key / "state.yaml").read_text())
    assert (state["tier"], state["waiting_on"]) == ("high", "Q01")


def test_cli_init_adopts_a_state_file_without_a_state(tmp_path, repo):
    work = tmp_path / "work"
    task = work / "platform_PROG-1013_port-metrics"
    task.mkdir(parents=True)
    (task / "state.yaml").write_text(yaml.safe_dump({"state": None, "prs": [{"number": 7}]}))
    assert bi_init(work, repo).returncode == 0
    state = yaml.safe_load((task / "state.yaml").read_text())
    assert (state["state"], state["prs"]) == ("requirements", [{"number": 7}])


@pytest.mark.parametrize(
    ("state", "guard", "files", "expected"),
    [
        ({"state": "requirements"}, "ready", [Brief(BRIEF)], ["brief.md: Q01 is still open"]),
        ({"state": "requirements"}, "ready", [Brief(BRIEF.replace("Q01 [open]", "Q01 [resolved]"))], []),
        ({"state": "requirements", "return_stack": ["design"]}, "return", [Brief(BRIEF)], []),
        ({"state": "design"}, "decided", [Decisions([{"id": "D01", "status": "proposed"}])], ["decisions.yaml: D01 is still proposed"]),
        ({"state": "design", "return_stack": ["implement"]}, "return", [Decisions([{"id": "D01", "status": "proposed"}])], ["decisions.yaml: D01 is still proposed"]),
        ({"state": "design"}, "decided", [Decisions([{"id": "D01", "status": "agreed"}, {"id": "D02", "status": "delegated"}])], []),
        ({"state": "design"}, "gap", [Decisions([{"id": "D01", "status": "proposed"}])], []),
        ({"state": "design", "return_stack": ["implement"]}, "decided", [State({})], ["state.yaml: return_stack is not empty; use 'return' to go back to implement"]),
        ({"state": "plan"}, "approved", [Brief(BRIEF), Decisions([{"id": "D01", "status": "proposed"}])], []),
    ],
)
def test_exit_problems(state, guard, files, expected):
    assert workflow.exit_problems(files, state, guard) == expected


AGENTS = CLAUDE_DIR / "agents"
GUARD_BULLET = re.compile(r"^\s*- `(\w+)`")


def agent_guards() -> set[str]:
    guards = set()
    for path in AGENTS.glob("bi-*.md"):
        in_guards = False
        for line in path.read_text().splitlines():
            if re.match(r"^\s*-?\s*Guards?:", line):
                in_guards = True
                if first := re.search(r"`(\w+)`", line.split(":", 1)[1]):
                    guards.add(first.group(1))
                continue
            if in_guards and (m := GUARD_BULLET.match(line)):
                guards.add(m.group(1))
            elif in_guards and line.strip() and not line.startswith(" "):
                in_guards = False
    return guards


def test_agent_guards_match_the_transition_table():
    table = {g for t in workflow.PROFILE_TRANSITIONS.values() for _, g in t}
    resolved_by_script = {"ready", "understood", "decided", "return", "next_step", "fixed"}
    dispatcher_only = {"summarized"}
    assert agent_guards() == (table - resolved_by_script - dispatcher_only) | {workflow.FINISHED}


def agent_section(agent: str, heading: str) -> str:
    text = (AGENTS / agent).read_text()
    start = text.index(heading) + len(heading)
    end = text.find("\n## ", start)
    return text[start : end if end != -1 else len(text)]


@pytest.mark.parametrize(
    ("agent", "heading"),
    [("bi-review.md", "## Lean profile"), ("bi-wrap.md", "## Lean profile")],
)
def test_lean_sections_ask_for_pattern_notes(agent, heading):
    section = agent_section(agent, heading)
    assert "pattern note" in section and "patterns.md" in section


def test_origin_base_reaches_review_and_wrap_ranges():
    dispatcher = (BI.parent.parent / "SKILL.md").read_text()
    wrap = (AGENTS / "bi-wrap.md").read_text()
    assert "do not give it" not in dispatcher.split("Give `base`")[1].split("\n")[0]
    assert "in place of the default branch name" in wrap
    assert "remove a leading `origin/`" in wrap


@pytest.mark.parametrize("name", ["decisions.yaml", "plan.yaml", "review.yaml", "state.yaml"])
def test_templates_parse(name):
    yaml.safe_load((BI.parent.parent / "templates" / name).read_text())


def test_cli_rejects_an_old_task(tmp_path, repo):
    work = tmp_path / "work"
    old = work / "platform_PROG-1013_port-metrics"
    old.mkdir(parents=True)
    (old / "worklog.md").write_text("# old")
    refused = bi_init(work, repo)
    assert refused.returncode == 1 and "build-it-v1" in refused.stderr


@pytest.mark.parametrize(
    ("branch", "origin_head", "expected"),
    [
        ("main", None, True),
        ("master", None, True),
        ("PROG-1013/port-metrics", None, False),
        ("develop", "develop", True),
        ("main", "develop", False),
    ],
)
def test_is_default_branch(branch, origin_head, expected):
    assert workflow.is_default_branch(branch, origin_head) is expected


def test_cli_init_requires_a_worktree(tmp_path, repo):
    work = tmp_path / "work"
    refused = bi(work, "init", "--repo", str(repo))
    assert refused.returncode != 0 and "--worktree" in refused.stderr
    assert not work.exists() and not (tmp_path / "worktrees").exists()


def commit_once(repo: Path) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-qm", "c", "--allow-empty"], check=True)


@pytest.mark.parametrize(
    ("ticket", "expected_key"), [([], "platform_PROG-2_export"), (["--ticket", "PROG-2"], "PROG-2")]
)
def test_cli_init_works_in_a_new_worktree(tmp_path, ticket, expected_key):
    path = clone_with_origin(tmp_path)
    (path / ".gitignore").write_text(".env\n.claude/\nconfig/local/\n.venv/\nnode_modules/\n")
    (path / ".env").write_text("TOKEN=x\n")
    (path / ".claude").mkdir()
    (path / ".claude" / "repo-profile.local.json").write_text('{"owned_paths": ["db/**"]}')
    (path / "config" / "local").mkdir(parents=True)
    (path / "config" / "local" / "dev.toml").write_text("debug = true\n")
    (path / ".venv" / "bin").mkdir(parents=True)
    (path / "node_modules" / "left-pad").mkdir(parents=True)
    subprocess.run(["git", "-C", str(path), "add", ".gitignore"], check=True)
    commit_once(path)
    work = tmp_path / "work"
    init = bi(work, "init", "--repo", str(path), "--worktree", "PROG-2/export", *ticket)
    assert init.returncode == 0, init.stderr
    key = json.loads(init.stdout)["key"]
    assert key == expected_key
    worktree = tmp_path / "worktrees" / "platform_PROG-2_export"
    assert subprocess.run(["git", "-C", str(worktree), "branch", "--show-current"], capture_output=True, text=True).stdout.strip() == "PROG-2/export"
    state = yaml.safe_load((work / key / "state.yaml").read_text())
    assert state["repos"] == [{"path": str(worktree.resolve()), "branch": "PROG-2/export", "base": "origin/main"}]
    assert json.loads((worktree / ".claude" / "repo-profile.local.json").read_text()) == {"owned_paths": ["db/**"]}
    assert not (worktree / ".venv").exists() and not (worktree / "node_modules").exists()


COPIED = [".claude/settings.local.json", ".claude/repo-profile.local.json", "tools/.claude/settings.local.json"]
SKIPPED = [
    "1Password/data.json",
    "gcloud/credentials.db",
    "gh/hosts.yml",
    "op/config",
    ".env",
    "config/local/dev.toml",
    "node_modules/x/index.js",
]


def init_worktree_with_ignored(tmp_path: Path, paths: list[str], fifo: str | None = None):
    repo = clone_with_origin(tmp_path)
    (repo / ".gitignore").write_text("*\n")
    for relative in paths:
        (repo / relative).parent.mkdir(parents=True, exist_ok=True)
        (repo / relative).write_text("{}\n")
    if fifo:
        (repo / fifo).parent.mkdir(parents=True, exist_ok=True)
        os.mkfifo(repo / fifo)
    subprocess.run(["git", "-C", str(repo), "add", "-f", ".gitignore"], check=True)
    commit_once(repo)
    init = bi(tmp_path / "work", "init", "--repo", str(repo), "--worktree", "feature")
    return init, tmp_path / "worktrees" / "platform_feature"


@pytest.mark.parametrize("ignored", [*COPIED, *SKIPPED])
def test_cli_init_copies_only_local_claude_files(tmp_path, ignored):
    init, worktree = init_worktree_with_ignored(tmp_path, [ignored])
    assert init.returncode == 0, init.stderr
    assert (worktree / ignored).exists() == (ignored in COPIED)


def test_cli_init_skips_special_files(tmp_path):
    init, worktree = init_worktree_with_ignored(tmp_path, [".claude/settings.local.json"], fifo="1Password/agent.sock")
    assert init.returncode == 0, init.stderr
    assert (worktree / ".claude" / "settings.local.json").exists()
    assert not (worktree / "1Password").exists()


def checkout_main(repo: Path) -> None:
    git_run(repo, "checkout", "-q", "main")


def checkout_other_branch(repo: Path) -> None:
    git_run(repo, "checkout", "-q", "-b", "elsewhere")


def checkout_detached(repo: Path) -> None:
    git_run(repo, "checkout", "-q", "--detach")


@pytest.mark.parametrize("checkout", [checkout_main, checkout_other_branch, checkout_detached])
def test_cli_init_starts_the_task_at_origin_default(tmp_path, repo, checkout):
    checkout(repo)
    (repo / "mine.txt").write_text("uncommitted")
    local_head = git_run(repo, "rev-parse", "HEAD")
    branch_before = git_run(repo, "branch", "--show-current")
    origin_commit = advance_origin(tmp_path, repo)
    init = bi_init(tmp_path / "work", repo)
    assert init.returncode == 0, init.stderr
    worktree = tmp_path / "worktrees" / "platform_PROG-1013_port-metrics"
    assert git_run(worktree, "rev-parse", "HEAD") == origin_commit != local_head
    assert git_run(worktree, "branch", "--show-current") == TASK_BRANCH
    assert git_run(worktree, "config", "--default", "none", "--get", f"branch.{TASK_BRANCH}.merge") == "none"
    state = yaml.safe_load((tmp_path / "work" / "platform_PROG-1013_port-metrics" / "state.yaml").read_text())
    assert state["repos"] == [{"path": str(worktree.resolve()), "branch": TASK_BRANCH, "base": "origin/main"}]
    assert git_run(repo, "branch", "--show-current") == branch_before
    assert git_run(repo, "rev-parse", "HEAD") == local_head
    assert (repo / "mine.txt").read_text() == "uncommitted"


def test_cli_init_stops_when_origin_is_unreachable(tmp_path, repo):
    git_run(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    work = tmp_path / "work"
    refused = bi_init(work, repo)
    assert refused.returncode == 1 and "not reachable" in refused.stderr
    assert not (tmp_path / "worktrees").exists() and not (work / "platform_PROG-1013_port-metrics").exists()


def test_cli_init_stops_without_origin_head(tmp_path, repo):
    git_run(repo, "config", "remote.origin.followRemoteHEAD", "never")
    git_run(repo, "remote", "set-head", "origin", "-d")
    work = tmp_path / "work"
    refused = bi_init(work, repo)
    assert refused.returncode == 1 and "set-head" in refused.stderr
    assert not (tmp_path / "worktrees").exists() and not (work / "platform_PROG-1013_port-metrics").exists()


@pytest.mark.parametrize(
    ("name", "landing", "expected"),
    [(None, workflow.PrLanding, "origin/main"), ("pr", workflow.PrLanding, "origin/main"), ("local", workflow.LocalLanding, "main")],
)
def test_landing_start_point(name, landing, expected):
    chosen = workflow.landing_named(name)
    assert isinstance(chosen, landing)
    assert chosen.start_point("main") == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [(None, None), ("pr", None), ("local", "main")],
)
def test_landing_branch_to_sync(name, expected):
    assert workflow.landing_named(name).branch_to_sync("main") == expected


def use_local_landing(repo: Path) -> None:
    (repo / ".claude").mkdir(exist_ok=True)
    (repo / ".claude" / "repo-profile.local.json").write_text('{"landing": "local"}')


def no_task_created(tmp_path: Path) -> bool:
    return not (tmp_path / "worktrees").exists() and not (tmp_path / "work" / "platform_PROG-1013_port-metrics").exists()


@pytest.mark.parametrize("checkout", [checkout_main, checkout_other_branch])
def test_cli_init_fast_forwards_the_local_default(tmp_path, repo, checkout):
    use_local_landing(repo)
    checkout(repo)
    (repo / "mine.txt").write_text("uncommitted")
    branch_before = git_run(repo, "branch", "--show-current")
    origin_commit = advance_origin(tmp_path, repo)
    init = bi_init(tmp_path / "work", repo)
    assert init.returncode == 0, init.stderr
    assert git_run(repo, "rev-parse", "main") == origin_commit
    worktree = tmp_path / "worktrees" / "platform_PROG-1013_port-metrics"
    assert git_run(worktree, "rev-parse", "HEAD") == origin_commit
    state = yaml.safe_load((tmp_path / "work" / "platform_PROG-1013_port-metrics" / "state.yaml").read_text())
    assert state["repos"] == [{"path": str(worktree.resolve()), "branch": TASK_BRANCH, "base": "main"}]
    assert git_run(repo, "branch", "--show-current") == branch_before
    assert (repo / "mine.txt").read_text() == "uncommitted"


@pytest.mark.parametrize("checkout", [checkout_main, checkout_other_branch])
def test_cli_init_refuses_a_local_default_ahead_of_origin(tmp_path, repo, checkout):
    use_local_landing(repo)
    git_run(repo, "commit", "-qm", "local only", "--allow-empty")
    local_head = git_run(repo, "rev-parse", "HEAD")
    checkout(repo)
    advance_origin(tmp_path, repo)
    refused = bi_init(tmp_path / "work", repo)
    assert refused.returncode == 1 and "main" in refused.stderr
    assert git_run(repo, "rev-parse", "main") == local_head
    assert no_task_created(tmp_path)


def test_cli_init_stops_when_an_uncommitted_edit_conflicts(tmp_path, repo):
    use_local_landing(repo)
    (repo / "shared.txt").write_text("original")
    git_run(repo, "add", "shared.txt")
    git_run(repo, "commit", "-qm", "add shared")
    git_run(repo, "push", "-q", "origin", "main")
    local_head = git_run(repo, "rev-parse", "HEAD")
    origin = git_run(repo, "remote", "get-url", "origin")
    other = tmp_path / "elsewhere" / "platform"
    subprocess.run(["git", "clone", "-q", origin, str(other)], check=True)
    (other / "shared.txt").write_text("changed upstream")
    git_run(other, "commit", "-qam", "change shared")
    git_run(other, "push", "-q", "origin", "main")
    (repo / "shared.txt").write_bytes(b"my edit\n")
    refused = bi_init(tmp_path / "work", repo)
    assert refused.returncode != 0
    assert git_run(repo, "rev-parse", "main") == local_head
    assert (repo / "shared.txt").read_bytes() == b"my edit\n"
    assert no_task_created(tmp_path)


@pytest.mark.parametrize("existing", ["worklog.md", "state.yaml"])
def test_cli_init_refusals_leave_no_worktree(tmp_path, repo, existing):
    commit_once(repo)
    work = tmp_path / "work"
    (work / "platform_tidy").mkdir(parents=True)
    (work / "platform_tidy" / existing).write_text("state: plan\n")
    assert bi(work, "init", "--repo", str(repo), "--worktree", "tidy").returncode == 1
    assert not (tmp_path / "worktrees").exists()
    assert "tidy" not in subprocess.run(["git", "-C", str(repo), "branch"], capture_output=True, text=True).stdout


def init_task_with_second_repo(tmp_path: Path):
    first = tmp_path / "platform"
    second = tmp_path / "api"
    for path in (first, second):
        clone_with_origin(tmp_path, path.name)
    (second / ".gitignore").write_text(".claude/\n")
    (second / ".claude").mkdir()
    (second / ".claude" / "settings.local.json").write_text("{}\n")
    subprocess.run(["git", "-C", str(second), "add", ".gitignore"], check=True)
    commit_once(second)
    work = tmp_path / "work"
    init = bi(work, "init", "--repo", str(first), "--worktree", "PROG-2/export", "--ticket", "PROG-2")
    assert init.returncode == 0, init.stderr
    return work, second


@pytest.mark.parametrize(("extra", "branch"), [([], "PROG-2/export"), (["--branch", "other"], "other")])
def test_cli_add_repo_adds_a_worktree(tmp_path, extra, branch):
    work, second = init_task_with_second_repo(tmp_path)
    before = yaml.safe_load((work / "PROG-2" / "state.yaml").read_text())["repos"]
    origin_commit = advance_origin(tmp_path, second)
    added = bi(work, "add-repo", "PROG-2", "--repo", str(second), *extra)
    assert added.returncode == 0, added.stderr
    worktree = workflow.worktree_path(tmp_path / "worktrees", second.resolve(), branch)
    assert subprocess.run(["git", "-C", str(worktree), "branch", "--show-current"], capture_output=True, text=True).stdout.strip() == branch
    repos = yaml.safe_load((work / "PROG-2" / "state.yaml").read_text())["repos"]
    assert repos == [*before, {"path": str(worktree), "branch": branch, "base": "origin/main"}]
    assert git_run(worktree, "rev-parse", "HEAD") == origin_commit
    assert (worktree / ".claude" / "settings.local.json").exists()


def test_cli_add_repo_leaves_state_unchanged_when_git_fails(tmp_path):
    work, second = init_task_with_second_repo(tmp_path)
    subprocess.run(["git", "-C", str(second), "branch", "PROG-2/export"], check=True)
    state = work / "PROG-2" / "state.yaml"
    before = state.read_bytes()
    added = bi(work, "add-repo", "PROG-2", "--repo", str(second))
    assert added.returncode == 1 and "git worktree add failed" in added.stderr and "already exists" in added.stderr
    assert state.read_bytes() == before


def test_cli_init_refuses_a_worktree_on_the_default_branch(tmp_path, repo):
    commit_once(repo)
    refused = bi(tmp_path / "work", "init", "--repo", str(repo), "--worktree", "main")
    assert refused.returncode == 1 and "default branch" in refused.stderr
    assert not (tmp_path / "worktrees").exists()


def test_cli_init_sets_the_reviewer(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo, "--reviewer", "agent").stdout)["key"]
    assert yaml.safe_load((work / key / "state.yaml").read_text())["reviewer"] == "agent"


@pytest.mark.parametrize(
    ("repo", "branch", "expected"),
    [
        ("/src/platform", "PROG-2/export", "/wt/platform_PROG-2_export"),
        ("/src/.config", "tidy", "/wt/config_tidy"),
        ("/src/api", "a/b/c", "/wt/api_a_b_c"),
    ],
)
def test_worktree_path(repo, branch, expected):
    assert workflow.worktree_path(Path("/wt"), Path(repo), branch) == Path(expected)


@pytest.mark.parametrize("profile", workflow.PROFILES)
@pytest.mark.parametrize(
    ("source", "guard", "expected"),
    [
        ("wrap", "agent_review", "pr_review"),
        ("pr_review", "clean", "done"),
        ("pr_review", "approved", "pr_fix"),
        ("pr_fix", "clean", "done"),
        ("pr_fix", "survives", "done"),
    ],
)
def test_agent_pr_review_runs_in_every_profile(profile, source, guard, expected):
    assert workflow.transition({"state": source, "profile": profile}, guard).state["state"] == expected


LOCAL_MSG = "state.yaml: landing is local, so no PR is open for an agent to review; use 'done'"


@pytest.mark.parametrize(
    ("reviewer", "prs", "landing", "guard", "expected"),
    [
        (None, [], None, "done", []),
        ("human", [{"number": 1}], None, "done", []),
        ("agent", [], None, "done", ["state.yaml: reviewer is agent; open the PRs and use 'agent_review', or set reviewer to human"]),
        ("agent", [{"number": 1}], None, "done", ["state.yaml: reviewer is agent; open the PRs and use 'agent_review', or set reviewer to human"]),
        ("agent", [{"number": 1}], None, "agent_review", []),
        ("human", [{"number": 1}], None, "agent_review", ["state.yaml: reviewer is not agent; use 'done'"]),
        (None, [{"number": 1}], None, "agent_review", ["state.yaml: reviewer is not agent; use 'done'"]),
        ("agent", [], None, "agent_review", ["state.yaml: no PR is open, so an agent cannot review it; use 'done'"]),
        (None, [], "local", "done", []),
        ("agent", [], "local", "done", []),
        (None, [], "local", "agent_review", [LOCAL_MSG]),
        ("agent", [], "local", "agent_review", [LOCAL_MSG]),
    ],
)
def test_wrap_exit_follows_the_reviewer(reviewer, prs, landing, guard, expected):
    state = {"state": "wrap", "reviewer": reviewer, "prs": prs, "landing": landing}
    assert workflow.exit_problems([State(state)], state, guard) == expected




def test_cli_transition_without_a_task(tmp_path):
    result = bi(tmp_path, "transition", "nothing-here", "ready")
    assert result.returncode == 1 and "bi.py init" in result.stderr


def test_cli_reports_invalid_yaml(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    (work / key / "decisions.yaml").write_text("[]\n- id: D01\n")
    result = bi(work, "validate", key)
    assert result.returncode == 1 and "decisions.yaml is not valid YAML" in result.stderr


@pytest.mark.parametrize(
    ("state", "files", "expected"),
    [
        ({"state": "requirements", "return_stack": []}, [], "ready"),
        ({"state": "requirements", "return_stack": ["design"]}, [], "return"),
        ({"state": "orient", "return_stack": []}, [], "understood"),
        ({"state": "orient", "return_stack": ["design"]}, [], "return"),
        ({"state": "design", "return_stack": []}, [], "decided"),
        ({"state": "design", "return_stack": ["implement"]}, [], "return"),
        ({"state": "implement"}, [Plan({"steps": [step(1, status="done", commit="abc"), step(2)]})], "next_step"),
        ({"state": "implement"}, [Plan({"steps": [step(1, status="done", commit="abc")]})], "done"),
        ({"state": "requirements", "profile": "lean", "return_stack": []}, [], "ready"),
        ({"state": "design", "profile": "lean", "return_stack": []}, [], "decided"),
        ({"state": "fix", "profile": "lean", "return_stack": []}, [], "fixed"),
    ],
)
def test_finished_resolves_from_the_state(state, files, expected):
    assert workflow.resolve_guard(state, workflow.FINISHED, files) == expected


@pytest.mark.parametrize("guard", ["gap", "new_criterion", "approach_changed", "contradicts"])
def test_named_guards_pass_through(guard):
    assert workflow.resolve_guard({"state": "design", "return_stack": ["implement"]}, guard, []) == guard


@pytest.mark.parametrize("source", ["direct", "plan", "review", "fix", "wrap", "pr_review", "pr_fix"])
def test_finished_needs_a_named_guard_elsewhere(source):
    with pytest.raises(TransitionError, match="name the guard"):
        workflow.resolve_guard({"state": source}, workflow.FINISHED, [])


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ([step(1, status="done", commit="abc"), step(3), step(2)], 2),
        ([step(1, status="done", commit="abc")], None),
        ([], None),
    ],
)
def test_first_todo_step(steps, expected):
    assert workflow.first_todo_step([Plan({"steps": steps})]) == expected


@pytest.mark.parametrize(
    ("state", "guard", "steps", "expected"),
    [
        ({"state": "implement", "step": 1}, "next_step", [step(1, status="done", commit="abc", scope_edits=[]), step(2)], []),
        ({"state": "implement", "step": 1}, "next_step", [step(1, status="done", commit="abc"), step(2)], ["plan.yaml: step 1 has no scope_edits; list each edit outside its scope, or write []"]),
        ({"state": "implement", "step": 2}, "done", [step(1, status="done", commit="a"), step(2, status="done", commit="b")], ["plan.yaml: step 2 has no scope_edits; list each edit outside its scope, or write []"]),
        ({"state": "implement", "step": 1}, "next_step", [step(1), step(2)], ["plan.yaml: step 1 is not marked done; set its status and commit"]),
        ({"state": "implement", "step": 2}, "done", [step(1, status="done", commit="a"), step(2)], ["plan.yaml: step 2 is not marked done; set its status and commit"]),
        ({"state": "implement", "step": 1}, "gate", [step(1)], []),
        ({"state": "implement", "step": None}, "done", [step(1)], []),
        ({"state": "implement", "step": 3}, "done", [step(1, status="done", commit="a")], ["plan.yaml: step 3 is missing; restore it or ask the user"]),
    ],
)
def test_implement_needs_its_step_done(state, guard, steps, expected):
    assert workflow.exit_problems([Plan({"steps": steps})], state, guard) == expected


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"status": "done", "commit": "abc"}, []),
        ({"status": "done"}, ["plan.yaml: step 1 is done but records no commit"]),
        ({"status": "done", "no_commit": "live GitHub step"}, []),
        ({"status": "started"}, ["plan.yaml: step 1 has status 'started'"]),
    ],
)
def test_step_status(overrides, expected):
    assert workflow.validate([Brief(BRIEF), Plan({"steps": [step(1, **overrides)]})]) == expected


@pytest.mark.parametrize(
    ("files", "scope_edits", "changed", "expected"),
    [
        (["a.py"], [], ["a.py"], []),
        (["a.py"], [], ["a.py", "b.py"], ["plan.yaml: step 1 changed b.py, which is in neither files nor scope_edits"]),
        (["a.py"], [{"file": "b.py", "decision": "D01"}], ["a.py", "b.py"], []),
        ([], [], ["x/a.py", "y/a.py"], ["plan.yaml: step 1 changed x/a.py, which is in neither files nor scope_edits", "plan.yaml: step 1 changed y/a.py, which is in neither files nor scope_edits"]),
        (["x"], [], ["x/a.py"], ["plan.yaml: step 1 changed x/a.py, which is in neither files nor scope_edits"]),
    ],
)
def test_scope_problems(files, scope_edits, changed, expected):
    plan = Plan({"steps": [step(files=files, scope_edits=scope_edits)]})
    assert plan.scope_problems(1, changed) == expected


def commit_file(repo: Path, name: str) -> str:
    (repo / name).write_text(name)
    subprocess.run(["git", "-C", str(repo), "add", name], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", name], check=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def test_cli_refuses_an_unlisted_changed_file(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    task = work / key
    (task / "brief.md").write_text(BRIEF)
    state = yaml.safe_load((task / "state.yaml").read_text())
    (task / "state.yaml").write_text(yaml.safe_dump({**state, "state": "implement", "step": 1}))
    commit = commit_file(repo, "other.py")

    def write_plan(**overrides):
        done = step(1, files=["wanted.py"], status="done", commit=commit, **overrides)
        (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [done]}))

    write_plan(scope_edits=[])
    refused = bi(work, "transition", key, "finished")
    assert refused.returncode == 1 and "other.py" in refused.stderr

    write_plan(scope_edits=[{"file": "other.py", "decision": "D01"}])
    (task / "decisions.yaml").write_text(yaml.safe_dump([decision("D01")]))
    assert json.loads(bi(work, "transition", key, "finished").stdout)["guard"] == "done"

    write_plan(scope_edits=[])
    (task / "state.yaml").write_text(yaml.safe_dump({**state, "state": "implement", "step": 1}))
    unknown = bi(work, "transition", key, "finished")
    assert unknown.returncode == 1 and "other.py" in unknown.stderr
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1, files=["wanted.py"], status="done", commit="0" * 40, scope_edits=[])]}))
    assert "0" * 40 in bi(work, "transition", key, "finished").stderr


def prepare_implement(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    task = work / key
    (task / "brief.md").write_text(BRIEF)
    state = yaml.safe_load((task / "state.yaml").read_text())
    (task / "state.yaml").write_text(yaml.safe_dump({**state, "state": "implement", "step": 1}))
    return work, key, task


def test_cli_finishes_a_step_with_no_commit(tmp_path, repo):
    work, key, task = prepare_implement(tmp_path, repo)
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1, status="done", no_commit="live GitHub step", scope_edits=[])]}))
    assert json.loads(bi(work, "transition", key, "finished").stdout)["guard"] == "done"


def test_cli_refuses_an_all_digit_commit_without_a_traceback(tmp_path, repo):
    work, key, task = prepare_implement(tmp_path, repo)
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1, status="done", commit=1234567, scope_edits=[])]}))
    refused = bi(work, "transition", key, "finished")
    assert refused.returncode == 1 and "1234567" in refused.stderr and "Traceback" not in refused.stderr


def test_cli_reports_a_missing_scope_edits_and_an_unlisted_file_together(tmp_path, repo):
    work, key, task = prepare_implement(tmp_path, repo)
    commit = commit_file(repo, "other.py")
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1, files=["wanted.py"], status="done", commit=commit)]}))
    refused = bi(work, "transition", key, "finished")
    assert "no scope_edits" in refused.stderr and "other.py" in refused.stderr


@pytest.mark.parametrize("status", ["agreed", "proposed", "delegated"])
@pytest.mark.parametrize("reverse_cost", ["high", "medium", "low"])
@pytest.mark.parametrize("owned", [True, None])
@pytest.mark.parametrize("shown", [True, False])
def test_costly_unseen_decisions(status, reverse_cost, owned, shown):
    entry = {"id": "D01", "status": status, "reverse_cost": reverse_cost, **({"owned": owned} if owned else {})}
    found = Decisions([entry]).costly_unseen(["D01"] if shown else [])
    costly = status == "delegated" and (reverse_cost == "high" or owned) and not shown
    assert found == ([entry] if costly else [])


@pytest.mark.parametrize("profile_name", ["full", "lean"])
def test_cli_reports_a_costly_decision_once(tmp_path, repo, profile_name):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo, "--profile", profile_name).stdout)["key"]
    task = work / key
    state = yaml.safe_load((task / "state.yaml").read_text())
    (task / "state.yaml").write_text(yaml.safe_dump({**state, "state": "plan"}))
    (task / "brief.md").write_text(BRIEF.replace("Q01 [open]", "Q01 [resolved]"))
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1)]}))
    rejected = [{"option": "B", "why": "slower"}]
    decisions = [
        {"id": "D01", "status": "delegated", "point": "p", "choice": "c", "reverse_cost": "high", "rejected": rejected, "serves": ["A01"]},
        {"id": "D02", "status": "delegated", "point": "p", "choice": "c", "reverse_cost": "medium", "serves": ["A01"]},
    ]
    (task / "decisions.yaml").write_text(yaml.safe_dump(decisions))
    first = json.loads(bi(work, "transition", key, "approved").stdout)
    expected = [{"id": "D01", "point": "p", "choice": "c", "reverse_cost": "high", "rejected": rejected}] if profile_name == "lean" else []
    assert first["decisions"] == expected
    after = yaml.safe_load((task / "state.yaml").read_text())
    assert after.get("decisions_shown", []) == (["D01"] if profile_name == "lean" else [])
    (task / "state.yaml").write_text(yaml.safe_dump({**after, "state": "plan"}))
    assert json.loads(bi(work, "transition", key, "approved").stdout)["decisions"] == []


def test_cli_tracks_the_implement_step(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    task = work / key
    (task / "brief.md").write_text(BRIEF)
    state = yaml.safe_load((task / "state.yaml").read_text())
    (task / "state.yaml").write_text(yaml.safe_dump({**state, "state": "plan"}))
    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1), step(2)]}))
    first, second = commit_file(repo, "a.py"), commit_file(repo, "b.py")

    entered = json.loads(bi(work, "transition", key, "approved").stdout)
    assert (entered["state"], entered["step"]) == ("implement", 1)
    assert "step 1 is not marked done" in bi(work, "transition", key, "finished").stderr

    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1, files=["a.py"], status="done", commit=first, scope_edits=[]), step(2)]}))
    moved = json.loads(bi(work, "transition", key, "finished").stdout)
    assert (moved["guard"], moved["step"]) == ("next_step", 2)

    (task / "plan.yaml").write_text(yaml.safe_dump({"steps": [step(1, files=["a.py"], status="done", commit=first), step(2, files=["b.py"], status="done", commit=second, scope_edits=[])]}))
    finished = json.loads(bi(work, "transition", key, "finished").stdout)
    assert (finished["guard"], finished["state"], finished["step"]) == ("done", "review", None)


def test_claude_dir_is_the_repo_copy():
    assert (CLAUDE_DIR / "agents").is_dir() and (CLAUDE_DIR / "hooks" / "code_checks.py").is_file()


def test_first_todo_step_ignores_non_integer_numbers():
    assert workflow.first_todo_step([Plan({"steps": [step("2a"), step(3)]})]) == 3


def decision(id_: str, status: str = "delegated", **fields):
    return {"id": id_, "status": status, **fields}


@pytest.mark.parametrize(
    ("decisions", "expected"),
    [
        ([], []),
        ([decision("D01", "agreed"), decision("D02", "proposed")], []),
        ([decision("D01", reverse_cost="low"), decision("D02", reverse_cost="high"), decision("D03", reverse_cost="medium")], ["D02", "D03", "D01"]),
        ([decision("D01"), decision("D02", reverse_cost="low")], ["D02", "D01"]),
        ([decision("D01", reverse_cost="high"), decision("D02", reverse_cost="high")], ["D01", "D02"]),
        ([decision("D01", reverse_cost="high"), decision("D02", "agreed", reverse_cost="high")], ["D01"]),
    ],
)
def test_ranked_decisions(decisions, expected):
    assert [d["id"] for d in workflow.ranked_decisions(decisions)] == expected


def test_status_slide():
    state = {"state": "implement", "profile": "lean", "tier": "high", "kind": "feature", "step": 2, "waiting_on": None,
             "log": [{"from": "plan", "guard": "approved", "to": "implement"}] * 10, "prs": [{"number": 7}],
             "repos": [{"path": "/r", "branch": "b", "base": "main"}]}
    plan = {"steps": [{"n": 1, "title": "one", "status": "done", "commit": "abc"}, {"n": 2, "title": "two"}]}
    slide = workflow.status_slide(state, plan)
    assert slide["steps"] == [{"n": 1, "title": "one", "status": "done", "commit": "abc"}, {"n": 2, "title": "two", "status": "todo", "commit": None}]
    assert len(slide["log"]) == workflow.LOG_ON_STATUS
    assert (slide["state"], slide["profile"], slide["step"], slide["task_kind"]) == ("implement", "lean", 2, "feature")
    assert slide["repos"] == [{"path": "/r", "branch": "b"}]


@pytest.mark.parametrize("profile_name", [None, *workflow.PROFILES])
def test_status_slide_profile_defaults_to_full(profile_name):
    assert workflow.status_slide({"state": "plan", "profile": profile_name}, {})["profile"] == (profile_name or "full")


@pytest.mark.parametrize(
    ("content", "decisions", "expected_kinds"),
    [
        ({}, [], ["status", "notes"]),
        ({}, [decision("D01")], ["status", "decisions", "notes"]),
        ({"slides": [{"kind": "trace"}, {"kind": "problem"}, {"kind": "map"}]}, [], ["problem", "map", "trace", "status", "notes"]),
        ({"slides": [{"kind": "status", "state": "stale"}, {"kind": "notes", "x": 1}]}, [], ["status", "notes"]),
        ({"slides": [{"kind": "extra"}, {"kind": "questions"}]}, [], ["questions", "status", "notes", "extra"]),
    ],
)
def test_build_deck_orders_and_generates_slides(content, decisions, expected_kinds):
    deck = workflow.build_deck(content, {"key": "k", "state": "plan"}, {}, decisions, "2026-11-30T00:00:00+00:00")
    assert [s["kind"] for s in deck["slides"]] == expected_kinds
    assert next(s for s in deck["slides"] if s["kind"] == "status")["state"] == "plan"
    assert deck["generated_at"] == "2026-11-30T00:00:00+00:00"


@pytest.mark.parametrize(("content", "expected"), [({}, "k"), ({"title": "PSE chain"}, "PSE chain")])
def test_build_deck_title(content, expected):
    assert workflow.build_deck(content, {"key": "k", "state": "plan"}, {}, [], "now")["title"] == expected


def test_cli_deck(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    task = work / key
    (task / "decisions.yaml").write_text(yaml.safe_dump([decision("D01", reverse_cost="high")]))
    (task / "deck-content.json").write_text(json.dumps({"title": "A <b> deck", "slides": [{"kind": "problem", "cards": []}]}))
    result = bi(work, "deck", key)
    assert result.returncode == 0, result.stderr
    paths = json.loads(result.stdout)
    deck = json.loads(Path(paths["data"]).read_text())
    assert [s["kind"] for s in deck["slides"]] == ["problem", "status", "decisions", "notes"]
    page = Path(paths["page"]).read_text()
    assert "<title>A &lt;b&gt; deck</title>" in page and "{{TITLE}}" not in page
    embedded = re.search(r'<script type="application/json" id="deck-data">(.*?)</script>', page, re.S).group(1)
    assert json.loads(embedded) == deck


@pytest.mark.parametrize(
    "data",
    [{"title": "</script><script>alert(1)</script>"}, {"rows": ["a < b", "<!--"]}],
)
def test_embedded_json_cannot_close_its_script_tag(data):
    text = workflow.embedded_json(data)
    assert "<" not in text and json.loads(text) == data


def test_cli_deck_rejects_bad_content(tmp_path, repo):
    work = tmp_path / "work"
    key = json.loads(bi_init(work, repo).stdout)["key"]
    (work / key / "deck-content.json").write_text("{not json")
    result = bi(work, "deck", key)
    assert result.returncode == 1 and "not valid JSON" in result.stderr


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (workflow.WorktreeFacts(exists=False, dirty=True, commits_ahead=3), ("skipped", "the worktree is already gone")),
        (workflow.WorktreeFacts(exists=True, dirty=True, commits_ahead=0), ("kept", "the worktree has uncommitted changes")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=2), ("kept", "the branch has 2 commit(s) that are not on the base branch")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=0), ("removed", None)),
    ],
)
def test_local_landing_keep_reason(facts, expected):
    assert workflow.LocalLanding().decide(facts) == expected


def git_run(path: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@e", *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def init_landed_task(tmp_path: Path, init_extra: list[str] | None = None):
    main = clone_with_origin(tmp_path)
    (main / ".gitignore").write_text(".claude/\n")
    (main / ".claude").mkdir()
    (main / ".claude" / "settings.local.json").write_text("{}")
    (main / ".claude" / "repo-profile.local.json").write_text('{"landing": "local"}')
    git_run(main, "add", ".gitignore")
    git_run(main, "commit", "-qm", "base")
    git_run(main, "push", "-q", "origin", "main")
    work = tmp_path / "work"
    init = bi(work, "init", "--repo", str(main), "--ticket", "CW-1", "--worktree", "CW-1/x")
    assert init.returncode == 0, init.stderr
    worktree = tmp_path / "worktrees" / "platform_CW-1_x"
    return main, work, worktree


def cleanup_entry(work: Path) -> dict:
    done = bi(work, "cleanup", "CW-1")
    assert done.returncode == 0, done.stderr
    (entry,) = json.loads(done.stdout)
    return entry


def branches(main: Path) -> str:
    return git_run(main, "branch", "--list", "CW-1/x")


def test_cli_cleanup_removes_a_landed_worktree(tmp_path):
    main, work, worktree = init_landed_task(tmp_path)
    (worktree / "f.txt").write_text("x")
    git_run(worktree, "add", "f.txt")
    git_run(worktree, "commit", "-qm", "work")
    git_run(main, "merge", "-q", "--ff-only", "CW-1/x")
    before = (work / "CW-1" / "state.yaml").read_text()
    entry = cleanup_entry(work)
    assert entry["action"] == "removed"
    assert not worktree.exists()
    assert str(worktree.resolve()) not in git_run(main, "worktree", "list")
    assert branches(main) == ""
    assert (work / "CW-1" / "state.yaml").read_text() == before
    assert cleanup_entry(work)["action"] == "skipped"


def make_tracked_edit(worktree: Path, main: Path) -> None:
    (worktree / ".gitignore").write_text("changed\n")


def make_untracked_file(worktree: Path, main: Path) -> None:
    (worktree / "new.txt").write_text("x")


def make_unlanded_commit(worktree: Path, main: Path) -> None:
    git_run(worktree, "commit", "-qm", "unlanded", "--allow-empty")


@pytest.mark.parametrize(
    ("make_unsafe", "cause"),
    [(make_tracked_edit, "uncommitted"), (make_untracked_file, "uncommitted"), (make_unlanded_commit, "not on the base")],
)
def test_cli_cleanup_keeps_an_unsafe_worktree(tmp_path, make_unsafe, cause):
    main, work, worktree = init_landed_task(tmp_path)
    make_unsafe(worktree, main)
    entry = cleanup_entry(work)
    assert entry["action"] == "kept"
    assert cause in entry["reason"]
    assert worktree.exists()
    assert branches(main) != ""


def test_cli_cleanup_skips_entries_it_must_not_touch(tmp_path, repo):
    work = tmp_path / "work"
    assert bi_init(work, repo, "--ticket", "CW-1").returncode == 0
    state_path = work / "CW-1" / "state.yaml"
    state = yaml.safe_load(state_path.read_text())
    state["repos"] = [{"path": str(repo), "branch": "main"}]
    state_path.write_text(yaml.safe_dump(state))
    entry = cleanup_entry(work)
    assert entry["action"] == "skipped"
    assert repo.exists()


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (workflow.WorktreeFacts(exists=False, dirty=False, commits_ahead=0), ("skipped", "the worktree is already gone")),
        (workflow.WorktreeFacts(exists=True, dirty=True, commits_ahead=0, pr_state="MERGED"), ("kept", "the worktree has uncommitted changes")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=0, pr_state=None), ("kept", "the branch has no pull request")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=0, pr_state="OPEN"), ("kept", "the pull request is open")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=0, pr_state="MERGED", has_remote_branch=False), ("kept", "the branch was never pushed to origin")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=2, pr_state="CLOSED"), ("kept", "the branch has 2 commit(s) that are not on origin")),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=0, pr_state="MERGED"), ("removed", None)),
        (workflow.WorktreeFacts(exists=True, dirty=False, commits_ahead=0, pr_state="CLOSED"), ("removed", None)),
    ],
)
def test_pr_landing_keep_reason(facts, expected):
    assert workflow.PrLanding().decide(facts) == expected


def init_pushed_task(tmp_path: Path, pr_state: str, landing: str | None = None):
    main, work, worktree = init_landed_task(tmp_path)
    (worktree / "f.txt").write_text("x")
    git_run(worktree, "add", "f.txt")
    git_run(worktree, "commit", "-qm", "work")
    git_run(worktree, "push", "-q", "origin", "CW-1/x")
    state_path = work / "CW-1" / "state.yaml"
    state = yaml.safe_load(state_path.read_text())
    state.update(state="done", landing=landing)
    state_path.write_text(yaml.safe_dump(state))
    stub_dir = tmp_path / "stub"
    stub_dir.mkdir()
    stub = stub_dir / "gh"
    stub.write_text('#!/bin/sh\nif [ -n "$GH_PR_STATE" ]; then echo "[{\\"state\\": \\"$GH_PR_STATE\\", \\"headRefOid\\": \\"$GH_HEAD_OID\\"}]"; else echo "[]"; fi\n')
    stub.chmod(0o755)
    return main, work, worktree, stub_dir


def sweep(work: Path, stub_dir: Path, pr_state: str) -> list[dict]:
    env = {**os.environ, "BI_WORK_ROOT": str(work), "PATH": f"{stub_dir}:{os.environ['PATH']}", "GH_PR_STATE": pr_state}
    done = subprocess.run([sys.executable, str(BI), "cleanup", "--merged"], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("landing", [None, "pr"])
def test_cli_cleanup_merged_removes_a_merged_worktree(tmp_path, landing):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "MERGED", landing)
    git_run(worktree, "commit", "-qm", "squash leaves this off main", "--allow-empty")
    git_run(worktree, "push", "-q", "origin", "CW-1/x")
    (entry,) = sweep(work, stub_dir, "MERGED")
    assert entry["action"] == "removed"
    assert not worktree.exists()
    assert branches(main) == ""


def move_worktree_to_old_path(tmp_path: Path, main: Path, work: Path, worktree: Path) -> Path:
    old = tmp_path / "platform-worktrees" / "CW-1_x"
    old.parent.mkdir()
    git_run(main, "worktree", "move", str(worktree), str(old))
    state_path = work / "CW-1" / "state.yaml"
    state = yaml.safe_load(state_path.read_text())
    state["repos"][0]["path"] = str(old)
    state_path.write_text(yaml.safe_dump(state))
    return old


@pytest.mark.parametrize("landing", ["local", "pr"])
def test_cli_cleanup_removes_a_worktree_at_an_old_path(tmp_path, landing):
    if landing == "local":
        main, work, worktree = init_landed_task(tmp_path)
        old = move_worktree_to_old_path(tmp_path, main, work, worktree)
        entry = cleanup_entry(work)
    else:
        main, work, worktree, stub_dir = init_pushed_task(tmp_path, "MERGED", "pr")
        old = move_worktree_to_old_path(tmp_path, main, work, worktree)
        (entry,) = sweep(work, stub_dir, "MERGED")
    assert entry["action"] == "removed"
    assert not old.exists()


def test_cli_cleanup_merged_keeps_an_open_pr(tmp_path):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "OPEN")
    (entry,) = sweep(work, stub_dir, "OPEN")
    assert entry["action"] == "kept"
    assert "open" in entry["reason"]
    assert worktree.exists()
    assert branches(main) != ""


def test_cli_cleanup_merged_ignores_tasks_it_must_not_sweep(tmp_path):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "MERGED", "local")
    assert sweep(work, stub_dir, "MERGED") == []
    state_path = work / "CW-1" / "state.yaml"
    state = yaml.safe_load(state_path.read_text())
    state.update(state="implement", landing=None)
    state_path.write_text(yaml.safe_dump(state))
    assert sweep(work, stub_dir, "MERGED") == []
    assert worktree.exists()


def test_cli_cleanup_merged_handles_each_repo_of_a_task_on_its_own(tmp_path):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "MERGED")
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", "-b", "main", str(other)], check=True)
    git_run(other, "commit", "-qm", "base", "--allow-empty")
    other_tree = tmp_path / "other-worktrees" / "CW-1_x"
    git_run(other, "worktree", "add", "-q", "-b", "CW-1/x", str(other_tree))
    state_path = work / "CW-1" / "state.yaml"
    state = yaml.safe_load(state_path.read_text())
    state["repos"].append({"path": str(other_tree), "branch": "CW-1/x", "base": "main"})
    state_path.write_text(yaml.safe_dump(state))
    stub = stub_dir / "gh"
    stub.write_text('#!/bin/sh\nif [ "$(basename "$PWD")" = CW-1_x ] && [ "$(basename "$(dirname "$PWD")")" = other-worktrees ]; then echo \'[{"state": "OPEN"}]\'; else echo \'[{"state": "MERGED"}]\'; fi\n')
    results = {r["path"]: r["action"] for r in sweep(work, stub_dir, "MERGED")}
    assert results == {str(worktree): "removed", str(other_tree): "kept"}
    assert not worktree.exists()
    assert other_tree.exists()


HOOK = Path(__file__).resolve().parents[3] / "hooks" / "worktree-cleanup.sh"
SETTINGS = Path(__file__).resolve().parents[3] / "settings.json"


def run_hook(work: Path, stub_dir: Path, pr_state: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "BI_WORK_ROOT": str(work), "PATH": f"{stub_dir}:{os.environ['PATH']}", "GH_PR_STATE": pr_state}
    return subprocess.run([str(HOOK)], capture_output=True, text=True, env=env)


def test_cleanup_hook_reports_what_it_removed_and_kept(tmp_path):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "MERGED")
    done = run_hook(work, stub_dir, "MERGED")
    assert done.returncode == 0
    assert str(worktree) in json.loads(done.stdout)["systemMessage"]
    assert not worktree.exists()


def test_cleanup_hook_stays_silent_for_an_open_pr(tmp_path):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "OPEN")
    done = run_hook(work, stub_dir, "OPEN")
    assert (done.returncode, done.stdout) == (0, "")
    assert worktree.exists()


def test_cleanup_hook_is_registered_under_session_start():
    commands = [h["command"] for group in json.loads(SETTINGS.read_text())["hooks"]["SessionStart"] for h in group["hooks"]]
    assert "$HOME/.claude/hooks/worktree-cleanup.sh" in commands


@pytest.mark.parametrize(("pruned_tip_matches", "action"), [(True, "removed"), (False, "kept")])
def test_cli_cleanup_merged_handles_a_pruned_remote_branch(tmp_path, pruned_tip_matches, action):
    main, work, worktree, stub_dir = init_pushed_task(tmp_path, "MERGED")
    tip = git_run(worktree, "rev-parse", "CW-1/x").strip()
    git_run(worktree, "update-ref", "-d", "refs/remotes/origin/CW-1/x")
    head = tip if pruned_tip_matches else "0" * 40
    env = {**os.environ, "BI_WORK_ROOT": str(work), "PATH": f"{stub_dir}:{os.environ['PATH']}", "GH_PR_STATE": "MERGED", "GH_HEAD_OID": head}
    done = subprocess.run([sys.executable, str(BI), "cleanup", "--merged"], capture_output=True, text=True, env=env)
    (entry,) = json.loads(done.stdout)
    assert entry["action"] == action


def test_cli_cleanup_deletes_the_branch_when_the_main_checkout_is_off_base(tmp_path):
    main, work, worktree = init_landed_task(tmp_path)
    (worktree / "f.txt").write_text("x")
    git_run(worktree, "add", "f.txt")
    git_run(worktree, "commit", "-qm", "work")
    git_run(main, "checkout", "-q", "-b", "elsewhere")
    git_run(main, "fetch", "-q", ".", "CW-1/x:main")
    assert cleanup_entry(work)["action"] == "removed"
    assert branches(main) == ""


PATTERNS = BI.parents[1] / "patterns.md"
PATTERN_SOURCE_DOMAINS = {
    "domainlanguage.com",
    "refactoring.guru",
    "martinfowler.com",
    "refactoring.com",
    "destroyallsoftware.com",
    "web.stanford.edu",
}


def pattern_entries() -> list[tuple[str, str]]:
    parts = re.split(r"^## (.+)$", PATTERNS.read_text(), flags=re.M)
    return list(zip(parts[1::2], parts[2::2]))


def test_pattern_reference_entries_have_every_field_and_an_allowed_source():
    entries = pattern_entries()
    assert entries
    for name, body in entries:
        for label in ("Fits", "Costs", "Signs"):
            assert re.search(rf"^- {label}: \S", body, flags=re.M), (name, label)
        link = re.search(r"^- Source: \[[^\]]+\]\(https?://(?:www\.)?([^/)]+)/[^)]*\)", body, flags=re.M)
        assert link, (name, "Source")
        assert link.group(1) in PATTERN_SOURCE_DOMAINS, (name, link.group(1))


@pytest.mark.parametrize(
    "consumer",
    [
        "skills/build-it/agendas.md",
        "agents/bi-direct.md",
        "agents/bi-plan.md",
        "agents/plan-critic.md",
        "agents/diff-critic.md",
        "skills/workflow-review/SKILL.md",
    ],
)
def test_design_consumers_name_the_pattern_reference(consumer):
    assert "patterns.md" in (BI.parents[3] / consumer).read_text()


@pytest.mark.parametrize(
    "agent",
    ["agents/diff-critic.md", "agents/plan-critic.md", "agents/refuter.md"],
)
def test_review_agents_name_the_hypothetical_findings_rule(agent):
    claude_dir = BI.parents[3]
    assert "hypothetical-findings.md" in (claude_dir / agent).read_text()
    assert (claude_dir / "skills/build-it/hypothetical-findings.md").is_file()


ATLASSIAN_PREFIX = "mcp__claude_ai_Atlassian__"
ATLASSIAN_READERS = {"bi-interview", "bi-orient", "bi-plan"}
ATLASSIAN_READ_TOOLS = {
    ATLASSIAN_PREFIX + name
    for name in (
        "getJiraIssue",
        "searchJiraIssuesUsingJql",
        "getAccessibleAtlassianResources",
    )
}
BI_AGENTS = sorted((Path(__file__).parents[3] / "agents").glob("bi-*.md"))


def agent_tools(path):
    line = next(l for l in path.read_text().splitlines() if l.startswith("tools:"))
    return {t.strip() for t in line.removeprefix("tools:").split(",")}


@pytest.mark.parametrize("path", BI_AGENTS, ids=lambda p: p.stem)
def test_bi_agents_get_only_their_atlassian_read_tools(path):
    tools = agent_tools(path)
    atlassian = {t for t in tools if t.startswith(ATLASSIAN_PREFIX)}
    assert atlassian == (ATLASSIAN_READ_TOOLS if path.stem in ATLASSIAN_READERS else set())
    assert "Bash" in tools


def test_dispatcher_always_gives_a_worktree():
    text = (BI.parents[1] / "SKILL.md").read_text()
    assert "Create a branch for the task" not in text
    init_line = next(line for line in text.splitlines() if "$BI init" in line)
    assert "[--profile lean --worktree" not in init_line
    assert " --worktree <branch>" in init_line
