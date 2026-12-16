#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
import argparse
import datetime
import html
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

import workflow
from workflow import Brief, Decisions, Plan, Review, State, TaskFile, TransitionError

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE.parent / "templates"
DECK_TEMPLATE = HERE.parent / "deck" / "deck.html"
TITLE_SLOT = "{{TITLE}}"
DATA_SLOT = "{{DATA}}"
HOOKS = HERE.parents[2] / "hooks"


def work_root() -> Path:
    return Path(os.environ.get("BI_WORK_ROOT", Path.home() / ".claude-work"))


def worktree_root() -> Path:
    return Path(os.environ.get("BI_WORKTREE_ROOT", Path.home() / "dev" / "worktrees"))


def task_dir(key: str) -> Path:
    return work_root() / key


def read_yaml(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return yaml.safe_load(path.read_text()) or default
    except yaml.YAMLError as error:
        raise SystemExit(f"{path} is not valid YAML. Rewrite the whole file as valid YAML.\n{error}") from None


def write_yaml(path: Path, data: Any) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def load(directory: Path, state: dict[str, Any] | None = None) -> list[TaskFile]:
    brief = directory / "brief.md"
    if state is None:
        state = read_yaml(directory / "state.yaml", {"state": "requirements"})
    return [
        Brief(brief.read_text() if brief.exists() else ""),
        Decisions(read_yaml(directory / "decisions.yaml", [])),
        Plan(read_yaml(directory / "plan.yaml", {})),
        Review(read_yaml(directory / "review.yaml", {})),
        State(state),
    ]


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def origin_head(repo: Path) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], capture_output=True, text=True
    )
    return result.stdout.strip().removeprefix("origin/") if result.returncode == 0 else None


def cmd_init(args: argparse.Namespace) -> int:
    repo = Path(git(Path(args.repo), "rev-parse", "--show-toplevel"))
    work_branch = args.worktree
    if workflow.is_default_branch(work_branch, origin_head(repo)):
        print(f"{work_branch} is the default branch, so the task would commit to it. Pass --worktree <new branch>.", file=sys.stderr)
        return 1
    key = workflow.derive_key(args.ticket, repo.name, work_branch)
    directory = task_dir(key)
    if (directory / "worklog.md").exists():
        print(f"{directory} holds an old task with a worklog.md. Use /build-it-v1 for it.", file=sys.stderr)
        return 1
    if read_yaml(directory / "state.yaml", {}).get("state"):
        print(f"{directory} already holds a task; resume it instead", file=sys.stderr)
        return 1
    landing = repo_landing(repo)
    here = start_task_branch(repo, work_branch, workflow.landing_named(landing))
    if here is None:
        return 1
    directory.mkdir(parents=True, exist_ok=True)
    for template in TEMPLATES.iterdir():
        target = directory / template.name
        if not target.exists():
            shutil.copyfile(template, target)
    existing = {k: v for k, v in read_yaml(directory / "state.yaml", {}).items() if v is not None}
    state = {**read_yaml(TEMPLATES / "state.yaml", {}), **existing}
    state.update(key=key, kind=args.kind, profile=args.profile, reviewer=args.reviewer, landing=landing, repos=[*[r for r in state.get("repos", []) if r != here], here])
    write_yaml(directory / "state.yaml", state)
    print(json.dumps({"key": key, "dir": str(directory)}))
    return 0


def start_task_branch(repo: Path, branch: str, landing: workflow.Landing) -> dict[str, str] | None:
    fetched = run_git(repo, "fetch", "-q", "origin")
    if fetched.returncode != 0:
        print(f"origin is not reachable:\n{fetched.stderr}", file=sys.stderr)
        return None
    default = origin_head(repo)
    if default is None:
        print(f"origin/HEAD is not set, so the default branch is unknown. Run: git -C {repo} remote set-head origin --auto", file=sys.stderr)
        return None
    to_sync = landing.branch_to_sync(default)
    if to_sync and not fast_forward(repo, to_sync, f"origin/{default}"):
        return None
    return add_worktree(repo, branch, landing.start_point(default))


def fast_forward(repo: Path, branch: str, upstream: str) -> bool:
    ahead = run_git(repo, "rev-list", "--count", f"{upstream}..{branch}")
    if ahead.returncode == 0 and ahead.stdout.strip() != "0":
        print(f"{branch} has {ahead.stdout.strip()} commit(s) that {upstream} does not have. Push or rebase it, then init again.", file=sys.stderr)
        return False
    checkout = branch_checkout(repo, branch)
    if checkout:
        moved = run_git(checkout, "merge", "-q", "--ff-only", upstream)
    else:
        moved = run_git(repo, "fetch", "-q", ".", f"{upstream}:{branch}")
    if moved.returncode != 0:
        print(f"could not fast-forward {branch} to {upstream}:\n{moved.stderr}", file=sys.stderr)
        return False
    return True


def branch_checkout(repo: Path, branch: str) -> Path | None:
    listing = git(repo, "worktree", "list", "--porcelain")
    for block in listing.split("\n\n"):
        fields = dict(line.split(" ", 1) for line in block.splitlines() if " " in line)
        if fields.get("branch") == f"refs/heads/{branch}":
            return Path(fields["worktree"])
    return None


def add_worktree(repo: Path, branch: str, start: str) -> dict[str, str] | None:
    worktree = workflow.worktree_path(worktree_root(), repo, branch)
    added = run_git(repo, "worktree", "add", "-q", "--no-track", "-b", branch, str(worktree), start)
    if added.returncode != 0:
        print(f"git worktree add failed:\n{added.stderr}", file=sys.stderr)
        return None
    copy_ignored_files(repo, worktree)
    return {"path": str(worktree), "branch": branch, "base": start}


def cmd_add_repo(args: argparse.Namespace) -> int:
    repo = Path(git(Path(args.repo), "rev-parse", "--show-toplevel"))
    path = task_dir(args.key) / "state.yaml"
    state = read_yaml(path, {})
    entry = start_task_branch(repo, args.branch or state["repos"][0]["branch"], workflow.landing_named(state.get("landing")))
    if entry is None:
        return 1
    state["repos"] = [*state["repos"], entry]
    write_yaml(path, state)
    print(json.dumps(entry))
    return 0


def repo_landing(repo: Path) -> str | None:
    profile = repo / ".claude" / "repo-profile.local.json"
    return json.loads(profile.read_text()).get("landing") if profile.exists() else None


def copy_ignored_files(repo: Path, worktree: Path) -> None:
    pathspecs = [f":(glob){pattern}" for pattern in workflow.WORKTREE_COPY_PATTERNS]
    ignored = git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--", *pathspecs).splitlines()
    for relative in ignored:
        target = worktree / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo / relative, target, follow_symlinks=False)


def run_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def local_facts(entry: dict[str, Any]) -> workflow.WorktreeFacts:
    path = Path(entry["path"])
    if not path.exists():
        return workflow.WorktreeFacts(exists=False, dirty=False, commits_ahead=0)
    dirty = bool(git(path, "status", "--porcelain"))
    ahead = int(git(path, "rev-list", "--count", f"{entry['base']}..{entry['branch']}"))
    return workflow.WorktreeFacts(exists=True, dirty=dirty, commits_ahead=ahead)


def pr_head(path: Path, branch: str) -> tuple[str | None, str | None]:
    listed = subprocess.run(["gh", "pr", "list", "--head", branch, "--state", "all", "--json", "state,headRefOid"], cwd=path, capture_output=True, text=True)
    if listed.returncode != 0:
        return None, None
    prs = json.loads(listed.stdout)
    chosen = next((pr for pr in prs if pr["state"] == "OPEN"), next(iter(prs), None))
    return (chosen["state"], chosen.get("headRefOid")) if chosen else (None, None)


def pr_facts(entry: dict[str, Any]) -> workflow.WorktreeFacts:
    path = Path(entry["path"])
    if not path.exists():
        return workflow.WorktreeFacts(exists=False, dirty=False, commits_ahead=0)
    branch = entry["branch"]
    remote = f"origin/{branch}"
    state, head_oid = pr_head(path, branch)
    has_remote = run_git(path, "rev-parse", "--verify", "-q", f"refs/remotes/{remote}").returncode == 0
    if has_remote:
        ahead = int(git(path, "rev-list", "--count", f"{remote}..{branch}"))
    elif state in ("MERGED", "CLOSED") and head_oid:
        has_remote = True
        ahead = 0 if git(path, "rev-parse", branch) == head_oid else 1
    else:
        ahead = 0
    return workflow.WorktreeFacts(
        exists=True,
        dirty=bool(git(path, "status", "--porcelain")),
        commits_ahead=ahead,
        pr_state=state,
        has_remote_branch=has_remote,
    )


def remove_worktree(entry: dict[str, Any], landing: workflow.Landing) -> str | None:
    path = Path(entry["path"])
    common = Path(git(path, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    main = common.parent
    removed = run_git(main, "worktree", "remove", str(path))
    if removed.returncode != 0:
        return removed.stderr.strip()
    deleted = run_git(main, "branch", "-D", entry["branch"])
    if deleted.returncode != 0:
        return f"the worktree is removed, but the branch delete failed: {deleted.stderr.strip()}"
    return None


def clean_entry(entry: dict[str, Any], landing: workflow.Landing, facts: workflow.WorktreeFacts) -> dict[str, Any]:
    action, reason = landing.decide(facts)
    if action == "removed":
        error = remove_worktree(entry, landing)
        action, reason = ("kept", error) if error else ("removed", None)
    return {"path": entry["path"], "branch": entry["branch"], "action": action, "reason": reason}


def clean_repos(state: dict[str, Any], landing: workflow.Landing, facts_of: Callable[[dict[str, Any]], workflow.WorktreeFacts]) -> list[dict[str, Any]]:
    results = []
    for entry in state.get("repos", []):
        if "base" not in entry:
            results.append({"path": entry["path"], "branch": entry["branch"], "action": "skipped", "reason": "not a worktree of this task"})
        else:
            results.append(clean_entry(entry, landing, facts_of(entry)))
    return results


def finished_pr_states() -> list[dict[str, Any]]:
    states = (read_yaml(path, {}) for path in sorted(work_root().glob("*/state.yaml")))
    return [state for state in states if state.get("state") == "done" and state.get("landing") in (None, "pr")]


def cmd_cleanup(args: argparse.Namespace) -> int:
    if args.merged:
        results = [r for state in finished_pr_states() for r in clean_repos(state, workflow.PrLanding(), pr_facts)]
    elif args.key:
        state = read_yaml(task_dir(args.key) / "state.yaml", {})
        results = clean_repos(state, workflow.LocalLanding(), local_facts)
    else:
        raise SystemExit("cleanup needs a key or --merged")
    print(json.dumps(results))
    return 0


def cmd_next_id(args: argparse.Namespace) -> int:
    ids = set().union(*(f.defined_ids() for f in load(task_dir(args.key))))
    print(workflow.next_id(ids, args.prefix))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    problems = workflow.validate(load(task_dir(args.key)))
    print("\n".join(problems) or "ok")
    return 1 if problems else 0


def commit_files(commit: str, repos: list[dict[str, Any]]) -> list[str] | None:
    for repo in repos:
        shown = subprocess.run(["git", "-C", repo["path"], "show", "--name-only", "--format=", str(commit)], capture_output=True, text=True)
        if shown.returncode == 0:
            return shown.stdout.split()
    return None


def scope_problems(state: dict[str, Any], plan: Plan, guard: str) -> list[str]:
    n = state.get("step")
    if state.get("state") != "implement" or guard not in ("next_step", "done") or n is None:
        return []
    step = plan.step(n)
    commit = step.get("commit") if step else None
    if not commit or step.get("no_commit") or step.get("status") != "done":
        return []
    changed = commit_files(commit, state.get("repos", []))
    if changed is None:
        return [f"plan.yaml: step {n} commit {commit} is in none of the repos in state.yaml"]
    return plan.scope_problems(n, changed)


def cmd_transition(args: argparse.Namespace) -> int:
    directory = task_dir(args.key)
    state = read_yaml(directory / "state.yaml", {})
    if not state.get("state"):
        print(f"{directory}/state.yaml has no state. Run `bi.py init` first.", file=sys.stderr)
        return 1
    files = load(directory, state)
    try:
        guard = workflow.resolve_guard(state, args.guard, files)
    except TransitionError as error:
        print(error, file=sys.stderr)
        return 1
    plan = next(f for f in files if isinstance(f, workflow.Plan))
    problems = workflow.validate(files) + workflow.exit_problems(files, state, guard)
    problems += scope_problems(state, plan, guard)
    if problems:
        print("Fix these before the transition:\n" + "\n".join(problems), file=sys.stderr)
        return 1
    try:
        result = workflow.transition(state, guard)
    except TransitionError as error:
        print(error, file=sys.stderr)
        return 1
    step = workflow.first_todo_step(files) if result.state["state"] == "implement" else None
    costly = []
    if workflow.profile(result.state) == "lean":
        decisions = next(f for f in files if isinstance(f, Decisions))
        costly = decisions.costly_unseen(result.state.get("decisions_shown") or [])
    shown = [*(result.state.get("decisions_shown") or []), *(d["id"] for d in costly)]
    new = {**result.state, "step": step, "live_write": workflow.live_write_stop(result.state, plan.data, step)}
    if shown:
        new["decisions_shown"] = shown
    write_yaml(directory / "state.yaml", new)
    reported = [{key: d.get(key) for key in ("id", "point", "choice", "reverse_cost", "rejected")} for d in costly]
    print(json.dumps({"guard": guard, "state": new["state"], "return_to": workflow.return_to(new), "step": new["step"], "live_write": new["live_write"], "decisions": reported, "summarize": result.summarize}))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    path = task_dir(args.key) / "state.yaml"
    value = None if args.value in ("null", "none", "") else args.value
    try:
        state = workflow.set_field(read_yaml(path, {}), args.field, value)
    except TransitionError as error:
        print(error, file=sys.stderr)
        return 1
    problems = workflow.validate(load(task_dir(args.key), state))
    if problems:
        print("Not set:\n" + "\n".join(problems), file=sys.stderr)
        return 1
    write_yaml(path, state)
    print("ok")
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    path = task_dir(args.key) / "plan.yaml"
    plan = read_yaml(path, {})
    results = {}
    for step in plan.get("steps") or []:
        check = step.get("check", {})
        if check.get("kind") == "command":
            cwd = Path(os.path.expanduser(check.get("cwd", ".")))
            run = subprocess.run(check["run"], shell=True, cwd=cwd, capture_output=True, text=True)
            results[step["n"]] = run.returncode == 0
            print(f"step {step['n']}: {'pass' if run.returncode == 0 else 'fail'}: {check['run']}")
    write_yaml(path, workflow.record_baseline(plan, results))
    return 0


def cmd_tier_floor(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(HOOKS))
    from code_checks import glob_match

    directory = task_dir(args.key)
    state = read_yaml(directory / "state.yaml", {})
    owned = list(workflow.DEFAULT_OWNED_PATHS)
    for repo in state.get("repos", []):
        profile = Path(repo["path"]) / ".claude" / "repo-profile.local.json"
        if profile.exists():
            owned += json.loads(profile.read_text()).get("owned_paths", [])
    paths = [f for s in read_yaml(directory / "plan.yaml", {}).get("steps") or [] for f in s.get("files", [])]
    print(workflow.tier_floor(paths, owned, glob_match))
    return 0


def cmd_deck(args: argparse.Namespace) -> int:
    directory = task_dir(args.key)
    state = read_yaml(directory / "state.yaml", {})
    if not state.get("state"):
        print(f"{directory}/state.yaml has no state. Run `bi.py init` first.", file=sys.stderr)
        return 1
    content_path = directory / "deck-content.json"
    try:
        content = json.loads(content_path.read_text()) if content_path.exists() else {}
    except json.JSONDecodeError as error:
        print(f"{content_path} is not valid JSON. Rewrite the whole file as valid JSON.\n{error}", file=sys.stderr)
        return 1
    now = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    deck = workflow.build_deck(content, state, read_yaml(directory / "plan.yaml", {}), read_yaml(directory / "decisions.yaml", []), now)
    out = directory / "deck"
    out.mkdir(exist_ok=True)
    page = out / "index.html"
    data = out / "deck.json"
    page.write_text(DECK_TEMPLATE.read_text().replace(TITLE_SLOT, html.escape(str(deck["title"]))).replace(DATA_SLOT, workflow.embedded_json(deck)))
    data.write_text(json.dumps(deck, indent=1, ensure_ascii=False, default=str))
    print(json.dumps({"page": str(page), "data": str(data)}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="bi.py")
    sub = parser.add_subparsers(required=True)
    init = sub.add_parser("init")
    init.add_argument("--repo", default=".")
    init.add_argument("--ticket")
    init.add_argument("--kind", choices=workflow.KINDS)
    init.add_argument("--profile", choices=workflow.PROFILES)
    init.add_argument("--reviewer", choices=workflow.REVIEWERS)
    init.add_argument("--worktree", metavar="BRANCH", required=True)
    init.set_defaults(func=cmd_init)
    add_repo = sub.add_parser("add-repo")
    add_repo.add_argument("key")
    add_repo.add_argument("--repo", required=True)
    add_repo.add_argument("--branch")
    add_repo.set_defaults(func=cmd_add_repo)
    for name, func in (("validate", cmd_validate), ("baseline", cmd_baseline), ("tier-floor", cmd_tier_floor), ("deck", cmd_deck)):
        p = sub.add_parser(name)
        p.add_argument("key")
        p.set_defaults(func=func)
    nxt = sub.add_parser("next-id")
    nxt.add_argument("key")
    nxt.add_argument("prefix", choices=["A", "Q", "D", "F"])
    nxt.set_defaults(func=cmd_next_id)
    setter = sub.add_parser("set")
    setter.add_argument("key")
    setter.add_argument("field", choices=sorted(workflow.SETTABLE))
    setter.add_argument("value")
    setter.set_defaults(func=cmd_set)
    cleanup = sub.add_parser("cleanup")
    cleanup.add_argument("key", nargs="?")
    cleanup.add_argument("--merged", action="store_true")
    cleanup.set_defaults(func=cmd_cleanup)
    trans = sub.add_parser("transition")
    trans.add_argument("key")
    trans.add_argument("guard")
    trans.set_defaults(func=cmd_transition)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
