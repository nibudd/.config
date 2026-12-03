import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hostile_commands import HOSTILE_COMMANDS

HOOK = Path(__file__).with_name("commit-gate.py")
_spec = importlib.util.spec_from_file_location("commit_gate", HOOK)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

HARNESS_FORM = "git commit -m \"$(cat <<'EOF'\nFix the parser's join\n\nBody\nEOF\n)\""


def run_hook(cwd, command):
    event = {"cwd": str(cwd), "tool_input": {"command": command}}
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True
    )


def findings(message):
    return list(gate.message_findings(message))


@pytest.mark.parametrize(
    "subject, blocked",
    [
        ("x" * 60, False),
        ("x" * 61, True),
        ("Fix the gate", False),
        ("Fix the gate CW-26", True),
        ("Fix the gate PROG-12", True),
        ("Fix the gate CO-3", True),
        ("Fix the gate NF-4", True),
        ("Fix the gate (#12)", True),
        ("Fix gate; add test", True),
        ("Fix gate and add test", True),
        ("Fix gate AND add test", True),
        ("Fix the android build", False),
    ],
)
def test_subject_rules(subject, blocked):
    assert bool(findings(subject)) is blocked


def test_ticket_key_in_body_passes():
    assert findings("Fix the gate\n\nSee CW-26; it and more") == []


@pytest.mark.parametrize(
    "message",
    [
        "Fix\n\nCo-Authored-By: Claude Sonnet <noreply@anthropic.com>",
        "Fix\n\nco-authored-by: Someone <a@anthropic.com>",
        "Fix\n\nGenerated with Claude Code",
        "Fix\n\nGENERATED WITH [CLAUDE CODE](x)",
    ],
)
def test_attribution_blocks(message):
    assert len(findings(message)) == 1


@pytest.mark.parametrize(
    "command, expected",
    [
        ('git commit -m "Fix it"', "Fix it"),
        ('git commit --message "Fix it"', "Fix it"),
        ('git commit --message="Fix it"', "Fix it"),
        ('git commit -am "Fix it"', "Fix it"),
        ('git commit -m "Fix it" -m "Body"', "Fix it\n\nBody"),
        ("git commit -F msg.txt", "From file\n\nBody"),
        ("git commit --file msg.txt", "From file\n\nBody"),
        ("git commit --file=msg.txt", "From file\n\nBody"),
        ("git commit -F - <<'EOF'\nFrom heredoc\nEOF", "From heredoc"),
        (HARNESS_FORM, "Fix the parser's join\n\nBody"),
        ("git -C . commit -m 'Fix it'", "Fix it"),
    ],
)
def test_message_reading(tmp_path, command, expected):
    (tmp_path / "msg.txt").write_text("From file\n\nBody\n")
    [commit] = list(gate.commits(str(tmp_path), command))
    assert (commit.message, commit.problem) == (expected, None)


@pytest.mark.parametrize(
    "command",
    [
        'git commit -m "$(git log -1 --format=%s)"',
        'git commit -m "prefix $(cat <<\'EOF\'\nx\nEOF\n)"',
        "git commit -F missing.txt",
        "git commit -F -",
    ],
)
def test_unreadable_message_blocks_naming_plain_form(tmp_path, command):
    result = run_hook(tmp_path, command)
    assert result.returncode == 2
    assert "git commit -m" in result.stderr


@pytest.mark.parametrize("command", ["git commit --no-edit", "git commit --amend --no-edit"])
def test_no_message_flag_skips_message_rules(tmp_path, command):
    assert run_hook(tmp_path, command).returncode == 0


def test_bad_message_blocks_with_all_findings(tmp_path):
    result = run_hook(tmp_path, f'git commit -m "Fix CW-26; add it ({"x" * 60})"')
    assert result.returncode == 2
    assert result.stderr.count("\n- ") >= 3


def test_clean_message_passes_through_hook(tmp_path):
    assert run_hook(tmp_path, HARNESS_FORM).returncode == 0


def test_attribution_in_harness_form_blocks(tmp_path):
    command = "git commit -m \"$(cat <<'EOF'\nFix it\n\nCo-Authored-By: Claude <x@anthropic.com>\nEOF\n)\""
    assert run_hook(tmp_path, command).returncode == 2


def test_no_commit_exits_zero(tmp_path):
    assert run_hook(tmp_path, "git status && echo hi").returncode == 0


@pytest.mark.parametrize("case", [pytest.param(case, id=case.id) for case in HOSTILE_COMMANDS])
def test_hook_finds_commit_only_where_runs_hold_one(tmp_path, case):
    expected = any(
        run[:2] == ("git", "commit")
        or (run[:2] == ("git", "-C") and run[3:4] == ("commit",))
        for run in case.runs
    )
    assert bool(list(gate.commits(str(tmp_path), case.line))) is expected


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def profiled_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    (repo / "a.py").write_text("one\ntwo\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    (repo / "a.py").write_text("one\nTWO\n")
    (repo / ".git/info/exclude").write_text(".claude/\n")
    profile = repo / ".claude/repo-profile.local.json"
    profile.parent.mkdir()
    profile.write_text(
        json.dumps({"checks": [{"glob": "**/*.py", "lint": ["printf 'a.py:2: bad line\\n'"]}]})
    )
    return repo


@pytest.mark.parametrize(
    "form",
    ["{cmd}", "cd {repo} && {cmd}", "git -C {repo} commit -m 'Fix it'", "cd {repo} && git commit --no-edit"],
)
def test_commit_blocks_on_code_check_findings(profiled_repo, tmp_path, form):
    command = form.format(repo=profiled_repo, cmd="git commit -m 'Fix it'")
    cwd = profiled_repo if form == "{cmd}" else tmp_path
    result = run_hook(cwd, command)
    assert result.returncode == 2
    assert "a.py:2: bad line" in result.stderr


def test_commit_passes_without_a_profile(profiled_repo):
    (profiled_repo / ".claude/repo-profile.local.json").unlink()
    assert run_hook(profiled_repo, "git commit -m 'Fix it'").returncode == 0


def test_bad_subject_and_finding_report_in_one_block(profiled_repo):
    result = run_hook(profiled_repo, f"git commit -m 'Fix it; {'x' * 60}'")
    assert result.returncode == 2
    assert "subject" in result.stderr and "a.py:2: bad line" in result.stderr


def test_first_commit_in_a_repo_without_head_passes(tmp_path):
    git(tmp_path, "init", "-q")
    assert run_hook(tmp_path, "git commit -m 'Add the first file'").returncode == 0


def test_checker_crash_shows_its_stderr(profiled_repo):
    head = subprocess.run(
        ["git", "-C", str(profiled_repo), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    obj = profiled_repo / ".git/objects" / head[:2] / head[2:]
    obj.chmod(0o644)
    obj.unlink()
    result = run_hook(profiled_repo, "git commit -m 'Fix it'")
    assert result.returncode == 2
    assert "code checks found problems" in result.stderr
    assert "fatal" in result.stderr or "Error" in result.stderr
