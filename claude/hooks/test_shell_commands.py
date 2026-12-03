import pytest

from hostile_commands import HOSTILE_COMMANDS
from shell_commands import COMMIT_CALL, UnparseableCommand, segments


@pytest.mark.parametrize("case", [pytest.param(case, id=case.id) for case in HOSTILE_COMMANDS])
def test_segments_match_hostile_runs(case):
    parsed = [tuple(segment.tokens) for segment in segments(case.line)]
    assert len(parsed) == len(case.runs)
    for run in case.runs:
        assert sum(seg[: len(run)] == run for seg in parsed) == 1


def test_segment_keeps_heredoc_body():
    command = "git commit -m \"$(cat <<'EOF'\nFix the parser's join\n\nBody\nEOF\n)\""
    bodies = {segment.tokens[0]: segment.heredoc for segment in segments(command)}
    assert bodies == {"git": "", "cat": "Fix the parser's join\n\nBody"}


def test_multi_line_quote_is_one_segment():
    found = list(segments('git commit -m "line one\nline two"'))
    assert [segment.tokens for segment in found] == [["git", "commit", "-m", "line one\nline two"]]


def test_segments_track_cd():
    found = list(segments("cd /tmp && git commit -m x", "/start"))
    assert [segment.cwd for segment in found] == ["/start", "/tmp"]


def test_unparseable_commit_call_raises_when_guarded():
    with pytest.raises(UnparseableCommand):
        list(segments("git commit -m 'unbalanced", guarded=COMMIT_CALL))
    assert list(segments("git commit -m 'unbalanced")) == []
