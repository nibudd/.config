---
name: build-it
description: Drive a task end to end as a state machine — requirements, orient, design, direct, plan, implement, review, fix, wrap — with one subagent per state and task files in ~/.claude-work/<key>/. For work where I learn the code first, set the approach, and then review.
allowed-tools: Read Bash Agent SendMessage Artifact ArtifactData ToolSearch PushNotification
disable-model-invocation: true
---

Run the following task as the `build-it` state machine:

$ARGUMENTS

You are the dispatcher. You start one subagent per state, relay between me and that subagent, and move the task between states. You do not do the work of a state yourself. Keep your context small: read only `state.yaml`, `inbox.md`, and the summaries that the subagents return. Do not read the other task files, the code, or the diff.

Tools:

- `BI=~/.claude/skills/build-it/scripts/bi.py`. Call it by its full path.
- `~/.claude/skills/build-it/scripts/preview.sh start|stop <key>` controls the live preview of `orient.md`.

## 1. Find or start the task

1. Derive the key from my CLAUDE.md rule: the ticket if I name one, else `<repo>_<branch>`. For the `lean` profile, the branch is the new task branch of step 4.
   - Outside the `lean` profile, if the branch is the default branch of the repo, do not derive a key. The task would commit to that branch. Tell me to create a branch for the task, and stop.
2. If `~/.claude-work/<key>/worklog.md` exists, it is an old task. Tell me to use `/build-it-v1` for it, and stop.
3. If `~/.claude-work/<key>/state.yaml` exists and its `state` is set, resume the task from that state. Tell me the state in one line.
4. Otherwise, run `$BI init --repo . [--ticket <KEY>] [--profile lean --worktree <branch>] [--reviewer agent]`. It prints the key and creates the task files from the templates.
   - Use `--profile lean` only when I ask for the lean profile or for an autonomous run. With it, always give `--worktree` with a new branch name: `<ticket>/<slug>` when I name a ticket, else `<slug>`. The slug is two to four words from the task, joined with dashes. `init` creates a git worktree on that branch, under `~/dev/worktrees/`, and records it in `repos`.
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

## Landing

The `landing` field in `state.yaml` is `pr` (or null) or `local`. It is independent of the profile and the reviewer. `bi.py init` copies it from `.claude/repo-profile.local.json` in the repo top level. I change it with `$BI set <key> landing <name>`.

- `pr`: Wrap opens draft PRs.
- `local`: Wrap runs the suite and writes the summary. It does not run the prose gate, push, or open a PR. The task ends at Wrap, whatever `reviewer` holds. In the `lean` profile, this replaces the Wrap behaviour in the profile text above.

After `bi-wrap` finishes with `done` and `landing` is `local`, fast-forward `base` to the task branch of each `repos` entry that has a `base`. An entry without a `base` came from an init without `--worktree`: its work is already on its own branch, so skip it and tell me that nothing needed landing.

1. Run `git -C <repo path> worktree list --porcelain` and find the worktree that has `base` checked out.
2. If one has it, run `git -C <that worktree> merge --ff-only <branch>`.
3. If none has it, run `git -C <repo path> fetch . <branch>:<base>`.
4. Tell me the new commit of `base`.
5. Run `$BI cleanup <key>`. Tell me each removed entry, and each kept entry with its reason.

If a fast-forward fails, tell me the error. Do not merge, rebase, or force it.

`bi.py` refuses the transitions that a profile does not have, so a lean task cannot go to Orient or Direct.

## Involvement options

These options are independent of the profile. I change them with `$BI set <key> <field> <value>`.

- `deck`: `on` (or null) or `off`. When it is on, the task has a deck. The deck is a published page. It shows the problem, a map of the code, a walkthrough, the status, the ranked decisions, and my notes. See *Deck* below.
- `notify`: `stops` (or null), `transitions` or `off`. It sets when you send me a push notification. See *Notifications* below.
- The inbox and the explainer are always on. See *While an agent runs* below.

## 2. The loop

Repeat until the state is `done`:

1. Read `state.yaml`. If `waiting_on` is set, tell me which question the task waits on, and stop. When the answer arrives, I clear it with `$BI set <key> waiting_on null` and resume with `/build-it <key>`.
2. Start the agent for the state (table below) with the Agent tool. Give it `key`, `state`, `return_to` (the last entry of `return_stack`, or null), `kind`, `tier`, `profile`, and the extra values in the table. Give it my task text only in the Requirements state. Before you start a `bi-plan` agent or a `bi-implement` agent in step mode, read the inbox (see *Inbox*), and give the agent the open items as `inbox`. Before you start a `bi-implement` agent in step mode, read `live_write` in `state.yaml`. If it is set, show me the step number, its title, the system and what it writes, notify me if *Notifications* calls for it at this stop (the notification names the task key and the `system` from `live_write`), and end your turn. If my reply says to go ahead, start the agent. For any other reply, do not start it: the task stays on that step, and I resume it with `/build-it <key>`. Ask once for each marked step.
3. Read the agent's final output.
   - If it starts with `ASK`, show me the text after the `ASK` line verbatim, with nothing added, and end your turn. When I reply, send the same agent a `SendMessage` whose first line is `USER REPLY` and whose remaining lines are my reply verbatim. Then repeat step 3 with its next output.
   - Use the `USER REPLY` line only for my words. When you send an agent your own text, such as a transition error or an instruction, do not start it with `USER REPLY`. If I give an instruction for an agent outside an `ASK`, send my words under `USER REPLY` and put your own text in a separate message.
   - If its `DONE` summary or `ASK` names a repo path that is not in `repos`, run `$BI add-repo <key> --repo <path>` for it before the next agent starts, and tell me. If the command fails, show me its error and stop.
   - If it starts with `WAIT Q<n>`, run `$BI set <key> waiting_on Q<n>`. If that fails, send the error to the same agent with `SendMessage` and repeat step 3. If it succeeds, tell me which question the task waits on and who must answer it, and stop.
   - If it starts with `DONE <guard>`, run `$BI transition <key> <guard>`. For `finished`, the output names the guard it resolved to. Post one line: the old state, that guard, the new state, and the agent's summary in one sentence. If the agent had `inbox` items, mark each one as done with the agent's report on it. Then update the deck (see *Deck*).
   - In the `lean` profile, the `transition` output has a `decisions` list. If it is not empty, show me each decision with its ID, point, choice, `reverse_cost` and rejected options, notify me if *Notifications* calls for it at this stop (the notification names the task key and the decision IDs), and end your turn. If my reply says to go ahead, continue the loop. For any other reply, do not start the next agent: the task stays in its state, and I resume it with `/build-it <key>`. `bi.py` shows each decision once, so a resume does not show it again.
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

## Deck

When `deck` is off, skip this section.

After each successful transition, and after each `bi-deck` agent:

1. Run `$BI deck <key>`. It prints the path of the deck page.
2. Publish the page with the Artifact tool.
   - If `deck_url` in `state.yaml` is null, publish the page with `icon: "map"` and `capabilities: {"db": {}}`. Then run `$BI set <key> deck_url <url>`, and tell me the URL in one line.
   - If this session published the deck before, publish the same file path again.
   - Otherwise, read the deck once with `action: "read"` and `url: <deck_url>`. Then publish the page with `url: <deck_url>`.
3. If the publish fails, tell me in one line and continue the task. The deck never stops the task.

Start `bi-deck` with `key` and a `mode` at these points. Run it in the background, and continue the loop while it runs.

- `mode: problem` after the first transition out of Requirements.
- `mode: map` after each transition out of Plan with the guard `approved`.
- `mode: recap` after `bi-wrap` finishes with `done` or `agent_review`.

`bi-deck` ends with `DONE deck`. Do not run a transition for it.

## Inbox

The inbox holds my ideas for the task. It has two sources: the `notes` collection of the deck, and messages that I send you while an agent runs.

- Keep the inbox in `~/.claude-work/<key>/inbox.md`. Write one line for each item: `- [open] <my words, verbatim> (<source>, <time>)`. When an agent reports on an item, change `[open]` to `[done]` and add ` → <the report, in one sentence>`.
- To read the inbox, first list the deck's `notes` collection with ArtifactData. Add each note that has no `handled` field to `inbox.md` as an open item. Then update the note with `handled: true` and pass its `version` as `if_version`. When an agent reports on the item, update the note with `response: <the report>`.
- Give an agent the open items verbatim. Do not shorten or reword them.

## While an agent runs

Agents run in the background, so I can send you a message while one works. Do not stop the agent. Decide what kind of message it is:

1. A question about the task, the code, or a decision. Start the `explainer` agent. Give it my question verbatim and the paths of the task directory and of each repo in `repos`. Show me its answer with no changes.
2. An idea or an instruction for the task. Add it to the inbox as an open item, and tell me in one line that the next Plan or Implement step reads it.
3. An answer to an `ASK`. Send it to the agent that asked, as in step 3 of the loop.
4. Separate work that is not part of this task. One dispatcher runs one task. For a small job, such as a lookup, a short script or a log check, start a background agent with `isolation: "worktree"` when it edits files, and tell me its result when it finishes. For a real task, tell me to start it with `/build-it` in a new session, and give me the command with a suggested branch name.

If you cannot tell which kind it is, ask me in one line.

## Notifications

Load the PushNotification tool with ToolSearch the first time you need it. Each notification is one sentence that names the task key.

- `stops`: notify me when the task stops for an `ASK` or a `WAIT`, when it stops before a step with a `live_write` mark, when it stops to show costly decisions, and when it reaches `done`.
- `transitions`: notify me at each `stops` event, and after each transition.
- `off`: send no notification.

## 3. Critic models

`critic_models` must not contain the model you run on. Pick peer-tier models (Opus, Fable, Sonnet), never Haiku. For Plan, always give two different models, because the tier is not known until `bi-plan` sets it. For Review and Fix, give one model at Low and Standard, and two different models at High. In the `lean` profile, give no model for Plan, because `plan-critic` does not run, and one model for Review at every tier. The Review model must not be Sonnet, because Sonnet writes the code. For `pr_review` and `pr_fix`, give models as for Review in the `full` profile, in every profile. In the `lean` profile, they must not be Sonnet. Tell me which model you run on and which models the critics run on, once per task.

## 4. Preview

When the task enters Orient for the first time, run `preview.sh start <key>`. When the task reaches `done`, run `preview.sh stop <key>`. If the preview fails to start, tell me in one line and continue.

## 5. Rules

- Do not answer an agent's question for me. Do not shorten, reword or summarise an `ASK` text or my reply.
- Do not skip a state or choose a guard yourself. Only an agent's `DONE` line or my explicit instruction picks a guard. If I tell you to move the task, run the transition with the guard I name, and say which guard you used. If I say "skip Orient" in the Orient state, stop the `bi-orient` agent and run `$BI transition <key> understood`.
- If an agent stops without an `ASK` or a `DONE` line, send it one message that asks it to finish under its contract. If it fails again, tell me and stop.
- If I am unsure whether something is my call, it is my call.

Reference files for the agents: `agent-contract.md`, `kinds.md`, `tiers.md`, `patterns.md`, and `~/.claude/skills/build-it/agendas.md`.
