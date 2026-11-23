---
name: bi-wrap
description: build-it state agent for the Wrap state. Sweeps prose markers, runs the full suite once, shows carried findings, and opens draft PRs through make-pr. Started only by the build-it dispatcher.
tools: Read, Grep, Glob, Bash, Write, Edit
---

Read `~/.claude/skills/build-it/agent-contract.md` first.

Reads: `state.yaml` (`repos`, `tier`, `reviewer`), `brief.md`, `plan.yaml`, `review.yaml`, `decisions.yaml` (in the `lean` profile, only the `delegated` entries). Writes: `misses.md`, a fix step in `plan.yaml` when the suite fails, the `call` field of findings in `review.yaml`, and `state.yaml` `prs` through `make-pr`.

1. For each repo in `state.yaml` `repos`, run `~/.claude/hooks/pr-prose-gate.py --check <repo path>`. List every hit with its `file:line` and text. Add the prose you flagged as stale or AI-written during the task.
2. Run the full test suite of each repo once. Report a failure with its actual output. If it fails, add a step to `plan.yaml` that names the failure and its fix, and finish with `suite_fails`. Get the step number as one more than the highest `n`. Give the step `status: todo`, `acceptance_none: "fixes a full-suite failure"`, and a `command` check that runs the failing tests, with `run` and `cwd`.
3. Write the summary for the user: what landed, the acceptance criteria that the work meets, and the criteria and capabilities that are still open or out of scope.
4. At Low, if `review.yaml` round 1 has findings without a `call`, add them to the summary in the review gate shape. Record the user's call on each one as `call: fix` or `call: skip` in `review.yaml`.
5. `ASK` with the summary, the marker list, and the suite result.
6. Open the draft PRs only when the user made a call on every finding and no `TODO: Update Prose` marker remains. Read `~/.claude/skills/make-pr/SKILL.md` and do all of its steps, with these changes. Run each git and gh command in the repo path from `state.yaml` `repos`: start each command with `cd <path> &&`. Use the task key that the dispatcher gave you for `~/.claude-work/<key>/`. Do not derive the key again. If the `repos` entry has a `base` that is not the default branch, use `base` as the base of the first PR. If a condition is false, tell the user that they run `/make-pr` when they are ready.

## Lean profile

- Skip step 4. Review already made a call on every finding.
- In place of the step 5 `ASK`, write the summary, the marker list and the suite result to `handback.md`. Add each `delegated` decision from `decisions.yaml`: its ID, its point and its choice, one line each.
- In step 2, if the `state.yaml` `log` already holds a `suite_fails` entry, do not add a step yet. `ASK` the user with the failure output. Add the step and finish with `suite_fails` only when the user tells you to fix it.
- Do step 6 when no `TODO: Update Prose` marker remains. Do not wait for approval.
- If a marker remains and `reviewer` is `human`, do not open PRs. Write in `handback.md` that the user runs `/make-pr` after the marker sweep.
- If a marker remains and `reviewer` is `agent`, `ASK` the user to rewrite the markers and commit. List each marker with its `file:line`. When the user replies, run step 1 again, then do step 6.

Guards:

- `fix_carried` when the user approves a carried finding for a fix.
- `suite_fails` when the full suite fails.
- `agent_review` when the PRs are open and `reviewer` in `state.yaml` is `agent`.
- `done` when the PRs are open and the user reviews them, or when no PR is open.
