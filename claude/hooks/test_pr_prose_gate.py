import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hostile_commands import HOSTILE_COMMANDS

HOOK = Path(__file__).with_name("pr-prose-gate.py")
_spec = importlib.util.spec_from_file_location("pr_prose_gate", HOOK)
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo_with_marker(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    (tmp_path / "base.txt").write_text("base\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    (tmp_path / "app.py").write_text('raise ValueError("TODO: Update Prose bad input")\n')
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "add marker")
    return tmp_path


def run_hook(cwd, command):
    event = {"cwd": str(cwd), "tool_input": {"command": command}}
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True
    ).returncode


@pytest.mark.parametrize(
    "command",
    [
        'for d in */migrations; do echo "${d%/migrations}"; done',
        "cat >> notes.md <<'EOF'\nthe model's partition\nEOF",
        "git commit -m 'update the gh pr template'",
    ],
)
def test_non_pr_commands_pass(repo_with_marker, command):
    assert run_hook(repo_with_marker, command) == 0


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --draft --title t --body-file body.md",
        "gh pr ready 12",
        "cd . && gh pr create --draft",
        "cd '.' && gh pr create --draft",
        "cd . && cat > body.md <<'EOF'\nthe model's partition\nEOF\ngh pr create --draft --body-file body.md",
    ],
)
def test_pr_commands_block_on_marker(repo_with_marker, command):
    assert run_hook(repo_with_marker, command) == 2


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --title 'unbalanced",
        "gh pr ready --title 'unbalanced",
        "echo \"$(gh pr create --title 'x)\"",
    ],
)
def test_unparseable_pr_line_blocks(tmp_path, command):
    event = {"cwd": str(tmp_path), "tool_input": {"command": command}}
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True
    )
    assert result.returncode == 2
    assert "could not parse" in result.stderr


def test_unparseable_line_without_pr_call_is_skipped(repo_with_marker):
    assert run_hook(repo_with_marker, "echo 'unbalanced") == 0


@pytest.mark.parametrize("relative", [False, True])
def test_pr_commands_check_repo_at_last_cd(repo_with_marker, tmp_path_factory, relative):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    if relative:
        command = f"cd {repo_with_marker.parent} && cd {repo_with_marker.name} && gh pr create --draft"
    else:
        command = f"cd {elsewhere} && git push && cd {repo_with_marker} && gh pr create --draft"
    assert run_hook(elsewhere, command) == 2


@pytest.mark.parametrize(
    "template",
    [
        'cd {elsewhere} && echo "about to gh pr create" && cd {repo} && gh pr create --draft',
        'cd {repo} && gh pr create --draft --title "Handle -R owner/other in gate"',
        "cd {repo} && gh pr create --draft && echo --repo owner/other",
    ],
)
def test_quoted_and_chained_text_is_not_parsed(repo_with_marker, tmp_path_factory, template):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    command = template.format(elsewhere=elsewhere, repo=repo_with_marker)
    assert run_hook(elsewhere, command) == 2


REMOTE = "git@github.com:owner/repo.git"
REPO_FLAGS = [
    '-R "owner/repo"',
    "-R github.com/owner/repo",
    "-R git@github.com:owner/repo", "-R owner/repo", "-Rowner/repo", "--repo owner/repo", "--repo=owner/repo"]


@pytest.mark.parametrize("flag", REPO_FLAGS)
def test_repo_flag_checks_matching_checkout(repo_with_marker, flag):
    git(repo_with_marker, "remote", "add", "origin", REMOTE)
    assert run_hook(repo_with_marker, f"gh pr create {flag} --draft") == 2


@pytest.mark.parametrize("flag", [f.replace("owner/repo", "other/thing") for f in REPO_FLAGS])
def test_repo_flag_blocks_without_matching_remote(repo_with_marker, flag):
    (repo_with_marker / "app.py").write_text("x = 1\n")
    git(repo_with_marker, "commit", "-q", "-am", "drop marker")
    git(repo_with_marker, "remote", "add", "origin", REMOTE)
    event = {"cwd": str(repo_with_marker), "tool_input": {"command": f"gh pr create {flag}"}}
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True
    )
    assert result.returncode == 2
    assert "other/thing" in result.stderr
    assert "cd into a local checkout" in result.stderr


def run_check(repo):
    return subprocess.run([sys.executable, str(HOOK), "--check", str(repo)], capture_output=True, text=True)


def test_check_reports_file_and_line(repo_with_marker):
    (repo_with_marker / "app.py").write_text('x = 1\ny = 2\nraise ValueError("TODO: Update Prose bad input")\n')
    git(repo_with_marker, "commit", "-q", "-am", "move marker")
    result = run_check(repo_with_marker)
    assert result.returncode == 1
    assert result.stdout.strip() == 'app.py:3: prose marker: raise ValueError("TODO: Update Prose bad input")'


def test_check_passes_clean_branch(repo_with_marker):
    (repo_with_marker / "app.py").write_text("x = 1\n")
    git(repo_with_marker, "commit", "-q", "-am", "drop marker")
    result = run_check(repo_with_marker)
    assert (result.returncode, result.stdout.strip()) == (0, "ok")


@pytest.mark.parametrize(
    ("prefix", "number", "flagged"),
    [
        ("PROG", "1225", True),
        ("CO", "42", True),
        ("CW", "10", True),
        ("NF", "01", True),
        ("PROG", "12345", True),
        ("SHA", "256", False),
        ("UTF", "16", False),
        ("ISO", "8601", False),
        ("cw", "12", False),
        ("XPROG", "12", False),
    ],
)
def test_violations_flag_ticket_keys(prefix, number, flagged):
    found = list(gate.violations([("app.py", 1, f"# see {prefix}-{number}")]))
    assert bool(found) == flagged


def test_violations_skip_markdown():
    assert list(gate.violations([("notes.md", 1, "see " + "PROG" + "-1225")])) == []


PR_SUBCOMMANDS = {("gh", "pr", "create"), ("gh", "pr", "ready")}


@pytest.mark.parametrize("case", [pytest.param(case, id=case.id) for case in HOSTILE_COMMANDS])
def test_gate_finds_pr_call_only_where_one_runs(tmp_path, case):
    runs_pr_call = any(run[:3] in PR_SUBCOMMANDS for run in case.runs)
    assert (gate.pr_target(str(tmp_path), case.line) is not None) == runs_pr_call


@pytest.mark.parametrize(
    ("opener", "terminator"),
    [
        ("<<'EOF'", "EOF"),
        ('<<"EOF"', "EOF"),
        ("<<EOF", "EOF"),
        ("<<-EOF", "\tEOF"),
    ],
)
def test_heredoc_body_is_not_a_command(tmp_path, opener, terminator):
    body = f"cat > body.md {opener}\ngh pr create opens the PR\n{terminator}"
    assert gate.pr_target(str(tmp_path), body) is None
    assert gate.pr_target(str(tmp_path), f"{body}\ngh pr create") is not None


def test_pr_call_in_command_substitution(repo_with_marker, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    command = f'cd {repo_with_marker} && echo "$(gh pr create --draft)"'
    assert run_hook(elsewhere, command) == 2
    assert gate.pr_target(str(elsewhere), "echo $(gh pr create -R owner/repo)") == (
        str(elsewhere),
        "owner/repo",
    )


@pytest.mark.parametrize("target", ["$(git rev-parse --show-toplevel)", '"$(pwd)"'])
def test_cd_into_substitution_keeps_cwd(repo_with_marker, target):
    command = f"cd {target} && gh pr create --fill"
    assert gate.pr_target(str(repo_with_marker), command) == (str(repo_with_marker), None)
    assert run_hook(repo_with_marker, command) == 2
