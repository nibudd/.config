#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

from shell_commands import (
    COMMIT_CALL,
    PLACEHOLDER_REF,
    TICKET_KEY,
    UnparseableCommand,
    segments,
)

SUBJECT_LIMIT = 60
PR_NUMBER = re.compile(r"\(#\d+\)")
AND_WORD = re.compile(r"\band\b", re.IGNORECASE)
ATTRIBUTION = re.compile(
    r"co-authored-by:[^\n]*(?:claude|anthropic)|generated with[^\n]*claude",
    re.IGNORECASE,
)
SHORT_MESSAGE_FLAG = re.compile(r"-[A-Za-z]*m(.*)")
PLAIN_FORM = (
    'Write the message as literal text: `git commit -m "subject"` '
    "or `git commit -F <file>`."
)


class Commit(NamedTuple):
    repo: str
    message: str | None
    problem: str | None


class MessageParts:
    def __init__(self, repo, segment, substitution_body):
        self.repo = repo
        self.segment = segment
        self.substitution_body = substitution_body
        self.parts = []
        self.problem = None

    def literal(self, value):
        if not PLACEHOLDER_REF.search(value):
            return value
        if PLACEHOLDER_REF.fullmatch(value) and self.substitution_body is not None:
            return self.substitution_body
        self.problem = "the message comes from a command substitution"
        return None

    def add_message(self, value):
        if (text := self.literal(value)) is not None:
            self.parts.append(text)

    def add_file(self, value):
        if value == "-":
            if self.segment.heredoc:
                self.parts.append(self.segment.heredoc)
            else:
                self.problem = "the message comes from stdin without a heredoc"
            return
        path = self.literal(value)
        if path is None:
            return
        try:
            with open(os.path.join(self.repo, os.path.expanduser(path))) as handle:
                self.parts.append(handle.read().strip())
        except OSError:
            self.problem = f"the message file {path} cannot be read"

    def read_args(self, args):
        index = 0
        while index < len(args):
            arg = args[index]
            following = args[index + 1] if index + 1 < len(args) else ""
            short = None if arg.startswith("--") else SHORT_MESSAGE_FLAG.fullmatch(arg)
            if arg == "--message" or (short and not short.group(1)):
                self.add_message(following)
                index += 1
            elif arg.startswith("--message="):
                self.add_message(arg[len("--message=") :])
            elif short:
                self.add_message(short.group(1))
            elif arg in ("-F", "--file"):
                self.add_file(following)
                index += 1
            elif arg.startswith("--file="):
                self.add_file(arg[len("--file=") :])
            index += 1
        return self

    def to_commit(self):
        message = "\n\n".join(self.parts) if self.parts else None
        return Commit(self.repo, message, self.problem)


def commit_arguments(segment):
    tokens = segment.tokens
    repo = segment.cwd
    index = 1
    while tokens[:1] == ["git"] and index < len(tokens):
        if tokens[index] == "-C" and index + 1 < len(tokens):
            repo = os.path.join(repo, os.path.expanduser(tokens[index + 1]))
            index += 2
        elif tokens[index] == "-c":
            index += 2
        elif tokens[index].startswith("-"):
            index += 1
        else:
            break
    if tokens[:1] == ["git"] and tokens[index : index + 1] == ["commit"]:
        return repo, tokens[index + 1 :]
    return None


def commits(cwd, command):
    substitution_body = None
    for segment in segments(command, cwd, COMMIT_CALL):
        found = commit_arguments(segment)
        if found:
            repo, args = found
            yield MessageParts(repo, segment, substitution_body).read_args(args).to_commit()
        substitution_body = (
            segment.heredoc if segment.tokens[:1] == ["cat"] and segment.heredoc else None
        )


def subject_findings(subject):
    if len(subject) > SUBJECT_LIMIT:
        yield f"subject is {len(subject)} characters; the limit is {SUBJECT_LIMIT}"
    if TICKET_KEY.search(subject):
        yield "subject names a ticket key"
    if PR_NUMBER.search(subject):
        yield "subject names a PR number"
    if ";" in subject:
        yield "subject holds a semicolon; keep it to one clause"
    if AND_WORD.search(subject):
        yield 'subject holds the word "and"; keep it to one clause'


def message_findings(message):
    subject = message.strip().split("\n", 1)[0]
    yield from subject_findings(subject)
    if ATTRIBUTION.search(message):
        yield "message holds a Claude or Anthropic attribution"


def commit_findings(commit):
    if commit.problem:
        yield f"cannot read the commit message: {commit.problem}. {PLAIN_FORM}"
    elif commit.message is not None:
        yield from message_findings(commit.message)


def is_git_repo(repo):
    return (
        subprocess.run(
            ["git", "-C", repo, "rev-parse", "--git-dir"], capture_output=True
        ).returncode
        == 0
    )


def has_head(repo):
    return (
        subprocess.run(
            ["git", "-C", repo, "rev-parse", "--verify", "-q", "HEAD"],
            capture_output=True,
        ).returncode
        == 0
    )


def code_check_findings(repo):
    if not is_git_repo(repo) or not has_head(repo):
        return
    checker = Path(__file__).with_name("code_checks.py")
    result = subprocess.run(
        [sys.executable, str(checker), "--check", repo], capture_output=True, text=True
    )
    if result.returncode:
        output = "\n".join(part for part in (result.stdout.strip(), result.stderr.strip()) if part)
        yield f"code checks found problems in {repo}:\n{output}"


def main():
    event = json.load(sys.stdin)
    try:
        found_commits = list(commits(event["cwd"], event["tool_input"]["command"]))
        found = [finding for commit in found_commits for finding in commit_findings(commit)]
        for repo in dict.fromkeys(commit.repo for commit in found_commits):
            found.extend(code_check_findings(repo))
    except UnparseableCommand:
        found = [f"cannot parse the command. Run the commit as a plain line. {PLAIN_FORM}"]
    if not found:
        return 0
    print("Commit blocked.\n" + "\n".join(f"- {line}" for line in found), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
