from typing import NamedTuple


class HostileCommand(NamedTuple):
    id: str
    line: str
    runs: list[tuple[str, ...]]


HOSTILE_COMMANDS = [
    HostileCommand(
        "quoted-argument",
        "git commit -m 'gh pr create later'",
        [("git", "commit", "-m")],
    ),
    HostileCommand(
        "quoted-chain",
        'echo "done && gh pr create --draft"',
        [("echo", "done && gh pr create --draft")],
    ),
    HostileCommand(
        "and-chain",
        "cd /tmp && gh pr create --draft",
        [("cd", "/tmp"), ("gh", "pr", "create")],
    ),
    HostileCommand(
        "semicolon-chain",
        "true; gh pr ready 3",
        [("true",), ("gh", "pr", "ready")],
    ),
    HostileCommand(
        "pipe",
        "gh pr create --fill | cat",
        [("gh", "pr", "create"), ("cat",)],
    ),
    HostileCommand(
        "newline-chain",
        "cd /tmp\ngh pr ready 4",
        [("cd", "/tmp"), ("gh", "pr", "ready")],
    ),
    HostileCommand(
        "trailing-comment",
        "echo hi # gh pr create",
        [("echo", "hi")],
    ),
    HostileCommand(
        "heredoc-body",
        "cat > body.md <<'EOF'\ngh pr create opens the PR\nEOF",
        [("cat",)],
    ),
    HostileCommand(
        "heredoc-unbalanced-quote",
        "cat > notes.md <<'EOF'\nthe model's partition\nEOF",
        [("cat",)],
    ),
    HostileCommand(
        "heredoc-then-command",
        "cat > body.md <<'EOF'\ntext\nEOF\ngh pr create --body-file body.md",
        [("cat",), ("gh", "pr", "create")],
    ),
    HostileCommand(
        "command-substitution",
        'echo "$(gh pr create --draft)"',
        [("echo",), ("gh", "pr", "create")],
    ),
    HostileCommand(
        "substitution-then-digit",
        'echo "v$(date +%Y)1" && gh pr create --draft',
        [("echo",), ("date", "+%Y"), ("gh", "pr", "create")],
    ),
    HostileCommand(
        "literal-placeholder-text",
        "echo SUBSTITUTION_0 && gh pr create --draft",
        [("echo", "SUBSTITUTION_0"), ("gh", "pr", "create")],
    ),
    HostileCommand(
        "quoted-commit-text",
        'echo "git commit -m x"',
        [("echo", "git commit -m x")],
    ),
    HostileCommand(
        "heredoc-commit-text",
        "cat <<'EOF'\ngit commit -m x\nEOF",
        [("cat",)],
    ),
    HostileCommand(
        "git-dash-c-commit",
        "git -C /tmp commit -m x",
        [("git", "-C", "/tmp", "commit", "-m")],
    ),
    HostileCommand(
        "harness-commit-heredoc",
        "git commit -m \"$(cat <<'EOF'\nFix the parser's join\n\nBody\nEOF\n)\"",
        [("git", "commit", "-m"), ("cat",)],
    ),
    HostileCommand(
        "continued-pr-create",
        "cd /tmp && \\\ngh pr create --draft",
        [("cd", "/tmp"), ("gh", "pr", "create")],
    ),
    HostileCommand(
        "continued-commit-flag",
        "git commit \\\n  -m x",
        [("git", "commit", "-m")],
    ),
]
