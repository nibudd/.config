#!/usr/bin/env python3
import json
import os
import re
import shlex
import subprocess
import sys

MARKER = "TODO: Update Prose"
TICKET_KEY = re.compile(r"\b(?:PROG|CO|CW|NF)-\d+\b")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)")
SEPARATORS = {"&&", "||", ";", "|", "&"}
PR_CALL = re.compile(r"gh\s+pr\s+(?:create|ready)")


class UnparseablePrCommand(Exception):
    pass


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True, check=True
    ).stdout


def segments(command):
    for line in command.splitlines():
        try:
            lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
            tokens = list(lexer)
        except ValueError:
            if PR_CALL.search(line):
                raise UnparseablePrCommand(line)
            continue
        current = []
        for token in tokens:
            if token in SEPARATORS:
                yield current
                current = []
            else:
                current.append(token)
        yield current


def repo_slug(value):
    parts = [part for part in value.split("/") if part]
    return "/".join(parts[-2:]) if len(parts) >= 2 else None


def repo_flag(args):
    for index, arg in enumerate(args):
        value = None
        if arg in ("-R", "--repo"):
            value = args[index + 1] if index + 1 < len(args) else None
        elif arg.startswith("--repo="):
            value = arg[len("--repo=") :]
        elif arg.startswith("-R"):
            value = arg[2:]
        if value and (slug := repo_slug(value)):
            return slug
    return None


def pr_target(cwd, command):
    for tokens in segments(command):
        if tokens[:2] == ["gh", "pr"] and tokens[2:3] in (["create"], ["ready"]):
            return cwd, repo_flag(tokens[3:])
        if tokens[:1] == ["cd"] and len(tokens) == 2:
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
    return None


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
    try:
        target = pr_target(event["cwd"], command)
    except UnparseablePrCommand:
        print(
            "PR blocked. The gate could not parse this command. Run the PR "
            "command as a plain `cd <repo> && gh pr ...` line.",
            file=sys.stderr,
        )
        return 2
    if not target:
        return 0
    repo, slug = target
    if slug:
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
