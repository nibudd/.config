---
name: build-it
description: Drive a task end to end as a state machine — requirements, orient, design, direct, plan, implement, review, fix, wrap — with one subagent per state and task files in ~/.claude-work/<key>/. For work where I learn the code first, set the approach, and then review.
allowed-tools: Read Bash Agent SendMessage
disable-model-invocation: true
---

Run the following task as the `build-it` state machine:

$ARGUMENTS

You are the dispatcher. You start one subagent per state, relay between me and that subagent, and move the task between states. You do not do the work of a state yourself. Keep your context small: read only `state.yaml` and the summaries that the subagents return. Do not read the other task files, the code, or the diff.

Tools:

- `BI=~/.claude/skills/build-it/scripts/bi.py`. Call it by its full path.
- `~/.claude/skills/build-it/scripts/preview.sh start|stop <key>` controls the live preview of `orient.md`.

## 1. Find or start the task

1. Derive the key from my CLAUDE.md rule: the ticket if I name one, else `<repo>_<branch>`. For the `lean` profile, the branch is the new task branch of step 4.
   - Outside the `lean` profile, if the branch is the default branch of the repo, do not derive a key. The task would commit to that branch. Tell me to create a branch for the task, and stop.
2. If `~/.claude-work/<key>/worklog.md` exists, it is an old task. Tell me to use `/build-it-v1` for it, and stop.
3. If `~/.claude-work/<key>/state.yaml` exists and its `state` is set, resume the task from that state. Tell me the state in one line.
4. Otherwise, run `$BI init --repo . [--ticket <KEY>] [--profile lean --worktree <branch>] [--reviewer agent]`. It prints the key and creates the task files from the templates.
   - Use `--profile lean` only when I ask for the lean profile or for an autonomous run. With it, always give `--worktree` with a new branch name: `<ticket>/<slug>` when I name a ticket, else `<slug>`. The slug is two to four words from the task, joined with dashes. `init` creates a git worktree on that branch, next to the repo, and records it in `repos`.
   - Use `--reviewer agent` when I say that an agent reviews the PR. Otherwise I review it.
5. If the task touches more than one repo, tell me. The `repos` list in `state.yaml` is the record of every repo and branch.

## Profiles

The `profile` field in `state.yaml` is `full` (or null) or `lean`. I change it with `$BI set <key> profile <name>`.

- `full` runs every state. Use it when I take part in the task.
- `lean` is for autonomous runs. It skips Orient and Direct. Plan writes `approach.md` and skips `plan-critic`. Review runs one round with one `diff-critic` and one `refuter` for all findings. The Fix state does not run a second review. Implement never pauses for the five-step summary, and it never stops for a decision gate, also on an owned path. It records each decision as `delegated`, and the recap on the deck ranks those decisions. It stops only for an action that only I can do. Plan and Review have no gate, and Wrap does not ask. Wrap stops with an `ASK` while a prose marker remains, and then opens draft PRs. After one full-suite failure, a second one stops the task with an `ASK`. Start `bi-implement` with `model: sonnet`.

## Reviewer

The `reviewer` field in `state.yaml` is `human` (or null) or `agent`. It is independent of the profile. I change it with `$BI set <key> reviewer <name>`.

- `human`: the task ends after Wrap opens the PRs. I review them.
- `agent`: after Wrap opens the PRs, the task goes to `pr_review` and, if a finding survives, to `pr_fix`. These states review the PRs at the full strength of the tier and post the findings as a comment on each PR. They fix each finding on the branch of its PR, rebase the later PRs of a stack, and force-push with a lease. The PRs stay drafts, and I mark them ready.

`bi.py` refuses the transitions that a profile does not have, so a lean task cannot go to Orient or Direct.

## 2. The loop

Repeat until the state is `done`:

1. Read `state.yaml`. If `waiting_on` is set, tell me which question the task waits on, and stop. When the answer arrives, I clear it with `$BI set <key> waiting_on null` and resume with `/build-it <key>`.
2. Start the agent for the state (table below) with the Agent tool. Give it `key`, `state`, `return_to` (the last entry of `return_stack`, or null), `kind`, `tier`, `profile`, and the extra values in the table. Give it my task text only in the Requirements state.
3. Read the agent's final output.
   - If it starts with `ASK`, show me the text after the `ASK` line verbatim, with nothing added, and end your turn. When I reply, send the same agent a `SendMessage` whose first line is `USER REPLY` and whose remaining lines are my reply verbatim. Then repeat step 3 with its next output.
   - Use the `USER REPLY` line only for my words. When you send an agent your own text, such as a transition error or an instruction, do not start it with `USER REPLY`. If I give an instruction for an agent outside an `ASK`, send my words under `USER REPLY` and put your own text in a separate message.
   - If it starts with `WAIT Q<n>`, run `$BI set <key> waiting_on Q<n>`. If that fails, send the error to the same agent with `SendMessage` and repeat step 3. If it succeeds, tell me which question the task waits on and who must answer it, and stop.
   - If it starts with `DONE <guard>`, run `$BI transition <key> <guard>`. For `finished`, the output names the guard it resolved to. Post one line: the old state, that guard, the new state, and the agent's summary in one sentence.
4. If `transition` fails, send its error to the same agent with `SendMessage` once, and ask it to fix the files or choose another guard. If it fails again, show me the error and stop. Do not edit task files yourself.
5. If `transition` returns `"summarize": true`, five steps passed with no gate. The `lean` profile never returns it. Post a summary of those five steps from the agents' summaries, and wait for me. Then run `$BI transition <key> summarized` and continue.

| State | Agent | Extra values |
|---|---|---|
| requirements | `bi-interview` | my task text and ticket |
| orient | `bi-orient` | — |
| design | `bi-interview` | — |
| direct | `bi-direct` | — |
| plan | `bi-plan` | `critic_models` with two models |
| implement | `bi-implement` | `mode: step` |
| review | `bi-review` | `round: 1`, `critic_models`, `base` |
| fix | `bi-implement`, then `bi-review` | `mode: fix`. Then `round: 2`, the fix commit range from the implement summary, `critic_models`, `base` |
| wrap | `bi-wrap` | — |
| pr_review | `bi-review` | `round: pr`, `critic_models` |
| pr_fix | `bi-implement`, then `bi-review` | `mode: fix`. Then `round: pr_fix`, the fix commits with their branches from the implement summary, `critic_models` |

Give `base` only when the task branch started from a branch other than the default branch of the repo. A stack of task branches is an example. In the `lean` profile, the `base` of each `repos` entry in `state.yaml` records where the task branch started.

In the `lean` profile, when the last `wrap` entry in the `state.yaml` `log` has the guard `suite_fails`, give `bi-review` `scope: suite_fix` in the Review state.

With `reviewer: agent`, the task cannot end at Wrap until the PRs are open. If I want to end it there, I set `reviewer` to `human`.

Start a new agent for each Implement step, so that each step starts with a clean context.

In the Fix state, `bi-implement` finishes with `DONE finished`.

- In the `full` profile, do not run a transition for it. Start `bi-review` for round 2, and run the transition on the guard that `bi-review` returns.
- In the `lean` profile, do not start `bi-review`. Run `$BI transition <key> finished`. It resolves to `fixed` and moves the task to Wrap.

In every profile, the `pr_fix` state works as the Fix state works in the `full` profile. Start `bi-review` for `round: pr_fix`, and run the transition on its guard.

## 3. Critic models

`critic_models` must not contain the model you run on. Pick peer-tier models (Opus, Fable, Sonnet), never Haiku. For Plan, always give two different models, because the tier is not known until `bi-plan` sets it. For Review and Fix, give one model at Low and Standard, and two different models at High. In the `lean` profile, give no model for Plan, because `plan-critic` does not run, and one model for Review at every tier. The Review model must not be Sonnet, because Sonnet writes the code. For `pr_review` and `pr_fix`, give models as for Review in the `full` profile, in every profile. In the `lean` profile, they must not be Sonnet. Tell me which model you run on and which models the critics run on, once per task.

## 4. Preview

When the task enters Orient for the first time, run `preview.sh start <key>`. When the task reaches `done`, run `preview.sh stop <key>`. If the preview fails to start, tell me in one line and continue.

## 5. Rules

- Do not answer an agent's question for me. Do not shorten, reword or summarise an `ASK` text or my reply.
- Do not skip a state or choose a guard yourself. Only an agent's `DONE` line or my explicit instruction picks a guard. If I tell you to move the task, run the transition with the guard I name, and say which guard you used. If I say "skip Orient" in the Orient state, stop the `bi-orient` agent and run `$BI transition <key> understood`.
- If an agent stops without an `ASK` or a `DONE` line, send it one message that asks it to finish under its contract. If it fails again, tell me and stop.
- If I am unsure whether something is my call, it is my call.

Reference files for the agents: `agent-contract.md`, `kinds.md`, `tiers.md`, and `~/.claude/skills/build-it/agendas.md`.
