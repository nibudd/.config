#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys

MARKER = "TODO: Update Prose"
TICKET_KEY = re.compile(r"\b(?:PROG|CO|CW|NF)-\d+\b")
PR_COMMAND = re.compile(r"\bgh\s+pr\s+(?:create|ready)\b")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
SEGMENT_CD = re.compile(
    r"""(?:^|&&|;|\|\||\n)[ \t]*cd[ \t]+(["']?)([^"'\n;&|]+?)\1[ \t]*(?=&&|;|\|\||\n|$)"""
)
REPO_FLAG = re.compile(r"(?:^|\s)(?:-R[ \t]*|--repo(?:[ \t]+|=))([\w.-]+/[\w.-]+)")


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, check=True
    ).stdout


def repo_dir(cwd, command_before_pr):
    for match in SEGMENT_CD.finditer(command_before_pr):
        cwd = os.path.join(cwd, os.path.expanduser(match.group(2)))
    return cwd


def has_remote_for(repo, slug):
    try:
        remotes = git(repo, "remote", "-v")
    except subprocess.CalledProcessError:
        return False
    ending = re.compile(rf"[/:]{re.escape(slug)}(?:\.git)?/?$", re.IGNORECASE)
    return any(
        ending.search(line.split()[1]) for line in remotes.splitlines() if line.strip()
    )


def base_ref(repo):
    try:
        return git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
    except subprocess.CalledProcessError:
        return "origin/main"


def added_lines(repo, base):
    current = None
    number = 0
    for line in git(repo, "diff", "-U0", f"{base}...HEAD").splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
        elif hunk := HUNK.match(line):
            number = int(hunk.group(1))
        elif line.startswith("+") and current:
            yield current, number, line[1:]
            number += 1


def violations(lines):
    for path, number, text in lines:
        if MARKER in text:
            yield f"{path}:{number}: prose marker: {text.strip()}"
        elif not path.endswith(".md") and TICKET_KEY.search(text):
            yield f"{path}:{number}: ticket key: {text.strip()}"


def check(repo):
    found = list(violations(added_lines(repo, base_ref(repo))))
    print("\n".join(found) or "ok")
    return 1 if found else 0


def main():
    event = json.load(sys.stdin)
    command = event["tool_input"]["command"]
    pr_call = PR_COMMAND.search(command)
    if not pr_call:
        return 0
    repo = repo_dir(event["cwd"], command[: pr_call.start()])
    if target := REPO_FLAG.search(command[pr_call.end() :]):
        slug = target.group(1)
        if not has_remote_for(repo, slug):
            print(
                f"PR blocked. The command targets {slug}, but {repo} has no "
                f"remote for it. cd into a local checkout of {slug} and run "
                "the command again.",
                file=sys.stderr,
            )
            return 2
    elif subprocess.run(
        ["git", "-C", repo, "rev-parse"], capture_output=True
    ).returncode:
        return 0
    found = list(violations(added_lines(repo, base_ref(repo))))
    if not found:
        return 0
    print(
        "PR blocked. The branch adds prose markers or ticket keys. "
        "List each hit below for the user. Do not remove a marker: the user "
        "rewrites marked prose. Strip a ticket key from prose you wrote. "
        "Flag a ticket key in prose the user wrote, and leave it.\n" + "\n".join(found),
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        sys.exit(check(sys.argv[2] if len(sys.argv) > 2 else "."))
    sys.exit(main())
