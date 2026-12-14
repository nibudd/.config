import itertools
import subprocess
import uuid
from pathlib import Path

import pytest

CONF = Path(__file__).parent / "claude-state.conf"
FORMAT_OPTIONS = ["window-status-format", "window-status-current-format"]
GLYPHS = {
    "waiting": "",
    "finished": "",
    "working": "",
    "started": "",
}
COLOURS = {
    "waiting": "themeyellow",
    "finished": "themered",
    "working": "themegreen",
    "started": "themeblue",
}
PRECEDENCE = ["waiting", "finished", "working", "started"]


class TmuxServer:
    def __init__(self, conf: Path | None):
        self.name = f"cw37-{uuid.uuid4().hex[:8]}"
        self.run("new-session", "-d", "-s", "t", "-n", "w")
        if conf is not None:
            self.run("source-file", str(conf))

    def run(self, *args: str) -> str:
        return subprocess.run(
            ["tmux", "-L", self.name, "-f", "/dev/null", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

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
        subprocess.run(["tmux", "-L", self.name, "kill-server"], capture_output=True)


@pytest.fixture
def tmux():
    server = TmuxServer(CONF)
    yield server
    server.stop()


@pytest.fixture(scope="module")
def default_expansion():
    server = TmuxServer(None)
    expansions = {option: server.expand(option) for option in FORMAT_OPTIONS}
    server.stop()
    return expansions


def tab(glyphs: list[str], colour: str) -> str:
    glyph_text = "".join(f" {glyph}" for glyph in glyphs)
    return f"#[bg=themeblack,fg={colour}]0:w{glyph_text}*#[default]"


@pytest.mark.parametrize("option", FORMAT_OPTIONS)
def test_no_state_matches_default_format(tmux, default_expansion, option):
    assert tmux.expand(option) == default_expansion[option]


@pytest.mark.parametrize("option", FORMAT_OPTIONS)
@pytest.mark.parametrize("state", PRECEDENCE)
def test_single_state_shows_glyph_and_colour(tmux, option, state):
    (pane,) = tmux.add_panes(1)
    tmux.set_state(pane, state)
    assert tmux.expand(option) == tab([GLYPHS[state]], COLOURS[state])


@pytest.mark.parametrize("states", itertools.permutations(PRECEDENCE, 2))
def test_panes_show_glyphs_in_pane_order_and_top_colour(tmux, states):
    panes = tmux.add_panes(2)
    for pane, state in zip(panes, states):
        tmux.set_state(pane, state)
    top = min(states, key=PRECEDENCE.index)
    expected = tab([GLYPHS[s] for s in states], COLOURS[top])
    assert tmux.expand("window-status-format") == expected


def test_pane_without_state_adds_no_glyph(tmux):
    panes = tmux.add_panes(2)
    tmux.set_state(panes[1], "working")
    assert tmux.expand("window-status-format") == tab([GLYPHS["working"]], COLOURS["working"])


@pytest.mark.parametrize("option", FORMAT_OPTIONS)
def test_clearing_last_state_restores_default(tmux, default_expansion, option):
    panes = tmux.add_panes(2)
    for pane in panes:
        tmux.set_state(pane, "finished")
    tmux.clear_state(panes[0])
    assert tmux.expand(option) == tab([GLYPHS["finished"]], COLOURS["finished"])
    tmux.clear_state(panes[1])
    assert tmux.expand(option) == default_expansion[option]
