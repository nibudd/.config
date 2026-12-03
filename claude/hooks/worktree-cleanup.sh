#!/usr/bin/env bash
# SessionStart: sweep worktrees of merged PRs and report what was removed or kept.
set -uo pipefail

bi="$(dirname "$0")/../skills/build-it/scripts/bi.py"

report=$("$bi" cleanup --merged 2>/dev/null | jq -r '
  map(select(.action == "removed" or (.action == "kept" and .reason != "the pull request is open")))
  | if length == 0 then empty
    else "Worktree cleanup:\n" + (map("- " + .action + " " + .path + (if .reason then " (" + .reason + ")" else "" end)) | join("\n"))
    end' 2>/dev/null) || report=""

if [ -n "$report" ]; then
  jq -n --arg m "$report" '{systemMessage: $m}'
fi

exit 0
