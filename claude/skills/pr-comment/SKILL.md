---
name: pr-comment
description: Assess one review comment on a GitHub PR. When the user agrees, apply the change on the right branch of a PR stack. Record a review miss, and give the user facts for the reply.
allowed-tools: Bash Read Grep Glob Edit Write
disable-model-invocation: true
---

Assess this PR review comment:

$ARGUMENTS

The argument is a comment URL, for example `https://github.com/<owner>/<repo>/pull/<n>#discussion_r<id>`.

## 1. Read the comment

1. Get the comment with `gh api repos/<owner>/<repo>/pulls/comments/<id>`. Record its `path`, `line`, `body`, `user.login` and `in_reply_to_id`.
2. Get the full thread. Run `gh api repos/<owner>/<repo>/pulls/<n>/comments --paginate`, and keep the comments that have the same root comment. The root comment is the comment that has no `in_reply_to_id`.
3. Get the PR head branch and base branch with `gh pr view <n> --json headRefName,baseRefName`.
4. Find the local repo. If the current directory is not a checkout of `<owner>/<repo>`, look for it under `~/dev/`. If you cannot find it, tell the user and stop.
5. Read the code at `path` on the head branch. Use `git show <head>:<path>`. Do not check out the branch in this step.

## 2. Assess the comment

Tell the user the following. Write in the user's `colleague` output style.

1. What the reviewer asks for, in one or two sentences.
2. Whether the reviewer is right. Give the evidence as `file:line`. When the comment refers to a pattern in another repo, read that repo and cite it.
3. The change that you recommend, or why you recommend no change.

Then stop. Do not change code until the user tells you to.

## 3. Apply the change

Do this step only when the user tells you to make a change.

1. Make sure the working tree is clean. If it is not clean, tell the user and stop.
2. Check out the PR head branch. Make the change. Run the targeted tests for what you changed. Commit.
3. Find the later PRs in the stack. Run `gh pr list --base <head branch> --json number,headRefName`. Repeat for each result until the list is empty.
4. If later PRs exist, check out the head branch of the last PR. Run `git rebase --update-refs <head branch>`. If the rebase stops on a conflict, run `git rebase --abort` and tell the user about the conflict.
5. Do not push. Tell the user which branches have new commits. Push with `git push --force-with-lease` only when the user tells you to. Never use `--force`.

## 4. Record the miss

Do this step only when the comment found a defect or a broken convention, and the change fixed it. A preference that the reviewer and the user settled differently is not a miss.

1. Get the task key from the branch name: the ticket key if the name starts with one, else `<repo>_<branch>` with each `/` replaced by `_`.
2. If `~/.claude-work/<key>/misses.md` exists, add one line in the format that the file comment gives. Use `human PR review` as the stage that found it. Name the stage that should have caught it.
3. If the file does not exist, do not create it.

## 5. Give the facts for the reply

Do this step only when the user asks for facts for the reply.

The user writes the reply. Do not write a draft reply, and do not write text in the user's voice. Give the facts that the reply can use, in STE-flavored style:

- What changed, with the commit hash and the branch.
- Which part of the comment the change answers, and which part it does not answer.
- Any fact from another repo or from the docs that supports the change, with its link.

Keep the facts to five lines or fewer.
