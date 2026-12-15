import itertools
import subprocess
import uuid
from pathlib import Path

import pytest

CONF = Path(__file__).parent / "status-bar.conf"
FORMAT_OPTIONS = ["window-status-format", "window-status-current-format"]
GLYPHS = {
    "waiting": "",
    "finished": "",
    "working": "",
    "started": "",
}
COLOURS = {
    "waiting": "#e5c890",
    "finished": "#e78284",
    "working": "#a6d189",
    "started": "#8caaee",
}
STATES = list(GLYPHS)
END_DIVIDER = "#[bg=#2a2338,nobold,noitalics]#[fg=#6c6485]│#[default]"


class TmuxServer:
    def __init__(self, conf: Path | None):
        self.name = f"claude-state-test-{uuid.uuid4().hex[:8]}"
        self.run("new-session", "-d", "-s", "t", "-n", "w")
        if conf is not None:
            self.run("source-file", str(conf))

    def run(self, *args: str) -> str:
        return subprocess.run(
            ["tmux", "-L", self.name, "-f", "/dev/null", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.rstrip("\n")

    def add_panes(self, count: int) -> list[str]:
        for _ in range(count - 1):
            self.run("split-window")
        return self.run("list-panes", "-F", "#{pane_id}").split("\n")

    def set_state(self, pane: str, state: str) -> None:
        self.run("set-option", "-p", "-t", pane, "@claude_state", state)

    def clear_state(self, pane: str) -> None:
        self.run("set-option", "-p", "-u", "-t", pane, "@claude_state")

    def expand(self, option: str) -> str:
        return self.run("display-message", "-p", f"#{{T:{option}}}")

    def stop(self) -> None:
        socket = Path(self.run("display-message", "-p", "#{socket_path}"))
        subprocess.run(["tmux", "-L", self.name, "kill-server"], capture_output=True)
        socket.unlink(missing_ok=True)


@pytest.fixture
def tmux():
    server = TmuxServer(CONF)
    yield server
    server.stop()


def tab(states: list[str]) -> str:
    glyph_text = "".join(f" #[fg={COLOURS[s]}]{GLYPHS[s]}#[default]" for s in states)
    return f" 0 w{glyph_text} {END_DIVIDER}"


@pytest.mark.parametrize("option", FORMAT_OPTIONS)
def test_no_state_shows_index_and_name_only(tmux, option):
    assert tmux.expand(option) == tab([])


def test_current_flag_is_dropped_and_other_flags_kept(tmux):
    tmux.add_panes(2)
    tmux.run("resize-pane", "-Z")
    assert tmux.expand("window-status-current-format") == f" 0 wZ {END_DIVIDER}"


def test_last_window_flag_is_dropped(tmux):
    tmux.run("new-window", "-n", "w")
    last = tmux.run("display-message", "-p", "-t", ":0", "#{window_flags}|#{T:window-status-format}")
    assert last == "-| 0 w "


@pytest.mark.parametrize("option", FORMAT_OPTIONS)
@pytest.mark.parametrize("state", STATES)
def test_single_state_shows_glyph_and_colour(tmux, option, state):
    (pane,) = tmux.add_panes(1)
    tmux.set_state(pane, state)
    assert tmux.expand(option) == tab([state])


@pytest.mark.parametrize("states", itertools.permutations(STATES, 2))
def test_panes_show_own_coloured_glyphs_in_pane_order(tmux, states):
    panes = tmux.add_panes(2)
    for pane, state in zip(panes, states):
        tmux.set_state(pane, state)
    assert tmux.expand("window-status-format") == tab(list(states))


def test_pane_without_state_adds_no_glyph(tmux):
    panes = tmux.add_panes(2)
    tmux.set_state(panes[1], "working")
    assert tmux.expand("window-status-format") == tab(["working"])


@pytest.mark.parametrize("option", FORMAT_OPTIONS)
def test_clearing_last_state_removes_glyphs(tmux, option):
    panes = tmux.add_panes(2)
    for pane in panes:
        tmux.set_state(pane, "finished")
    tmux.clear_state(panes[0])
    assert tmux.expand(option) == tab(["finished"])
    tmux.clear_state(panes[1])
    assert tmux.expand(option) == tab([])
