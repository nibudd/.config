---
name: workflow-review
description: Analyze recent Claude Code session history and suggest workflow improvements
allowed-tools: Read Bash Grep Glob WebSearch WebFetch
disable-model-invocation: true
---

Review the user's recent Claude Code usage and suggest workflow improvements.

Steps:

0. **Pick up where the last review left off.** Look for previous reviews at `~/.claude-work/workflow-review/workflow-review-*.md` and read the most recent one's status section. Report on anything still outstanding **before** proposing anything new — a deferred item that's now unblocked usually beats a fresh idea. Note whether whatever it was waiting on has actually happened.
1. Take into account any comments/suggestions i have from $ARGUMENTS
1. Read `~/.claude/history.jsonl` to understand recent session patterns (tools used, common tasks, repeated prompts, errors encountered, types of questions or tasks I spend extra time on)
2. Check what's currently configured:
   - `~/.claude/settings.json` for hooks and settings
   - `~/.claude/skills/` for installed skills
   - `~/.claude.json` for MCP servers
   - `~/.claude/CLAUDE.md` for directives
3. Look for patterns like:
   - Repetitive tasks that could become a skill or command
   - Manual steps that could be automated with hooks
   - Frequent questions about libraries that would benefit from an MCP server
   - Recurring corrections or preferences not yet captured in CLAUDE.md
   - Permission prompts that could be pre-allowed in settings
4. Research external sources for ideas I might be missing:
   - Search the web for current suggestions, new ideas, and recommendations on Claude Code / agentic-coding workflows, prompting, and productivity practices.
   - Review the official Claude Code documentation (https://docs.claude.com/en/docs/claude-code) for features, commands, hooks, settings, or integrations that exist but I'm not currently using — cross-reference against what step 2 found is configured.
   - Prefer recent, reputable sources; note when a suggested feature depends on a Claude Code version newer than mine.
5. **Turn review misses into Gotchas.** Read every `misses.md` and the `## Misses` section of every old `worklog.md` under `~/.claude-work/`. Group the misses by defect class. For each class that appears twice or more and that `diff-critic.md` or `plan-critic.md` does not already name under `## Gotchas`, propose one Gotchas line: the class, how to recognise it in a diff, and one real example as `file:line`. Where a lint rule or a type check could catch the class mechanically, propose that instead, because a deterministic check beats a prompt. Wait for my approval before you edit an agent.
6. **Audit which rules only prose enforces.** Read, under `~/.config/claude/`, `skills/**`, `agents/*.md`, `hooks/*`, `CLAUDE.md`, `contexts/*.md`, `output-styles/*.md`, and the build-it files in `skills/build-it/` (`SKILL.md`, `agent-contract.md`, `agendas.md`, `kinds.md`, `tiers.md`, the templates). Collect each rule that a model must remember to follow. Then read the hooks in `~/.config/claude/settings.json`, `~/.config/claude/hooks/*`, and the `bi.py` subcommands and the validators in `workflow.py`, both in `~/.config/claude/skills/build-it/scripts/`. Skip each rule that one of them already enforces, and name that enforcement in one line so I can see what you checked. Code enforces a rule when it blocks the result that the rule prevents. If the enforcement has a gap, keep the gap as a candidate only when you find a miss through that gap. Keep the rules that code could enforce. For each, find miss evidence in `~/.claude/history.jsonl` (my corrections), the `~/.claude/projects/*/*.jsonl` transcripts, every `misses.md` and `## Misses` section under `~/.claude-work/`, and the git history of my repos (the commit messages with me as author). The harness usually deletes transcripts that are older than a few weeks, so the git history is often the only evidence of an old miss. Cite a session or a file, not only a count. Write "no miss found" where there is none. Rank the candidates by how often the rule is missed, then by the cost of a miss (high: a wrong commit, PR, external post or state change; low: a style slip that review catches). Report at most 10. Put them in a `## Determinism` section of the review file as a table with the columns rank, rule, location (`file:line`), mechanism and where it goes (setting, hook, script, validator or `bi.py` subcommand), and miss evidence. Propose only: edit no hook, script or agent without my approval. Record each candidate I accept in the status section as outstanding.
7. **Find pattern candidates.** Read `~/.claude/skills/build-it/patterns.md`. Read the `pattern:` fields in every `decisions.yaml` and the pattern names in the findings of every `review.yaml` under `~/.claude-work/`. Search the web for design patterns and practices that fit the design calls I make and that the file does not hold. Report each candidate with its evidence and a source on an allowed domain (listed in the `patterns.md` header). Put them in a `## Patterns` section of the review file. Edit `patterns.md` only after I approve, and record each accepted edit in the status section as outstanding.
8. **Assess the pattern use and the sources.** From the same `pattern:` fields, the entries cited in review findings, and the web, assess how well build-it applies the patterns (for example `pattern: none` where an entry fit, or an entry cited where it did not) and how useful each source is. Report the sources to drop, the sources to add, and the evidence for each, under `## Patterns`. Edit `patterns.md` only after I approve. When the approved change adds or drops a source, also update the allowed domains in the `patterns.md` header and `PATTERN_SOURCE_DOMAINS` in `build-it/scripts/test_workflow.py`. Record each accepted edit in the status section as outstanding.
9. Suggest concrete improvements:
   - Specific skills, hooks, or MCPs to add (with examples)
   - Claude Code features/commands I'm not using yet that fit my patterns
   - CLAUDE.md directives to add or refine
   - Settings changes
   - Process changes the user could make themselves

Keep suggestions actionable and prioritized. Focus on the highest-impact improvements first. Separate "capture what I already do" changes from "new ideas worth trying" so I can tell which are safe vs. experimental.

Write the review to `~/.claude-work/workflow-review/workflow-review-<YYYY-MM-DD>.md` — a fixed key rather than a ticket, since these reviews form one continuous series regardless of where the session is running — and with a `## Determinism` section from step 6, and always with a status section at the end recording what's done, what's outstanding, and what each outstanding item is waiting on. Step 0 of the next review reads it. Keep that section current as items land.
