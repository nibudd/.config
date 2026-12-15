import json
import os
import subprocess
import uuid
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).parent
SCRIPT = HOOKS_DIR / "tmux-claude-state.sh"
SETTINGS = HOOKS_DIR.parent / "settings.json"
SCRIPT_COMMAND = "$HOME/.claude/hooks/tmux-claude-state.sh"


class TmuxServer:
    def __init__(self, name: str):
        self.name = name

    def run(self, *args: str) -> str:
        return subprocess.run(
            ["tmux", "-L", self.name, "-f", "/dev/null", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def pane_id(self) -> str:
        return self.run("display-message", "-p", "#{pane_id}")

    def pane_state(self, pane: str) -> str:
        return self.run("display-message", "-p", "-t", pane, "#{@claude_state}")

    def hook_env(self, pane: str | None) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        socket = self.run("display-message", "-p", "#{socket_path}")
        env["TMUX"] = f"{socket},0,0"
        if pane is not None:
            env["TMUX_PANE"] = pane
        return env

    def fire(self, state: str, pane: str | None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(SCRIPT), state],
            env=self.hook_env(pane),
            capture_output=True,
            text=True,
        )


@pytest.fixture
def tmux():
    server = TmuxServer(f"claude-state-test-{uuid.uuid4().hex[:8]}")
    server.run("new-session", "-d", "-s", "t")
    socket = Path(server.run("display-message", "-p", "#{socket_path}"))
    yield server
    subprocess.run(["tmux", "-L", server.name, "kill-server"], capture_output=True)
    socket.unlink(missing_ok=True)


@pytest.mark.parametrize("state", ["started", "working", "finished", "waiting"])
def test_script_sets_pane_option(tmux, state):
    pane = tmux.pane_id()
    result = tmux.fire(state, pane)
    assert result.returncode == 0
    assert tmux.pane_state(pane) == state


def test_ended_unsets_option(tmux):
    pane = tmux.pane_id()
    tmux.fire("working", pane)
    tmux.fire("ended", pane)
    assert tmux.pane_state(pane) == ""


def test_no_tmux_pane_changes_nothing(tmux):
    pane = tmux.pane_id()
    tmux.fire("working", pane)
    result = tmux.fire("finished", None)
    assert result.returncode == 0
    assert tmux.pane_state(pane) == "working"


def registrations() -> list[tuple[str, str | None, str]]:
    hooks = json.loads(SETTINGS.read_text())["hooks"]
    return [
        (event, group.get("matcher"), hook["command"])
        for event, groups in hooks.items()
        for group in groups
        for hook in group["hooks"]
    ]


@pytest.mark.parametrize(
    "event, matcher, state",
    [
        ("SessionStart", None, "started"),
        ("UserPromptSubmit", None, "working"),
        ("PreToolUse", None, "working"),
        ("PostToolUse", None, "working"),
        ("Stop", None, "finished"),
        ("StopFailure", None, "finished"),
        ("Notification", "permission_prompt|elicitation_dialog", "waiting"),
        ("SessionEnd", None, "ended"),
    ],
)
def test_event_registers_script_with_state(event, matcher, state):
    assert (event, matcher, f"{SCRIPT_COMMAND} {state}") in registrations()


@pytest.mark.parametrize(
    "event, command",
    [
        ("SessionStart", "$HOME/.claude/hooks/workflow-review-nudge.sh"),
        ("SessionStart", "$HOME/.claude/hooks/worktree-cleanup.sh"),
        ("Stop", "$HOME/.claude/hooks/claude-work-sync.sh"),
        ("Stop", "$HOME/.claude/hooks/code_checks.py"),
        ("PreToolUse", "$HOME/.claude/hooks/commit-gate.py"),
        ("PreToolUse", "$HOME/.claude/hooks/pr-prose-gate.py"),
        ("PostToolUse", "$HOME/.claude/hooks/code_checks.py"),
    ],
)
def test_existing_hooks_still_registered(event, command):
    assert any(e == event and c == command for e, _, c in registrations())
