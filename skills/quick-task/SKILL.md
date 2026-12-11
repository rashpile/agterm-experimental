---
name: quick-task
description: Use when a development task is small enough for one session without the full make-task workflow — a few files, one subsystem, no real design fork — and should end as a tested, reviewed commit on the current branch. `--agterm` runs it in an agterm companion session instead of here. Triggers on "quick-task", "/quick-task", "quick task", "just do this small change", "small fix, commit it", "run this as a quick task in a companion".
argument-hint: "[--agterm] <task text>"
---

# quick-task

One session takes a small task from text to a commit on the current branch: understand → size check →
plan → implement → verify → review → commit → report. No run state, no dashboard, no worktree, no stash.

Invocation: `/quick-task [--agterm] <task text>`, or `/quick-task --brief <file>` (the companion's form:
the file holds the task and its context).

- `--agterm` → "Run in an agterm companion" below, then stop.
- `--brief <file>` → read the file; it is the task. Then go on with step 1.
- Otherwise the task text is the task.

## Questions

A question goes to the user when its answer needs their knowledge or taste. Ask as many as the task
needs, one `AskUserQuestion` at a time: a short context, 2–4 options, the recommended one first with its
label ending in "(Recommended)", each option's trade-off in its description. A question that is trivial,
or has an answer a reasonable engineer would accept, is decided without asking and listed under
"Assumptions" in the report.

## 1. Start

```bash
git rev-parse --show-toplevel && git rev-parse --abbrev-ref HEAD && git status --porcelain=v1 -uall
```

- Not a git repo → do the task, skip step 7, and say so in the report.
- Keep the `--porcelain` list: these are the **user's dirty paths**. They are the user's work in
  progress, not the task's.
- `HEAD` printed (detached) → ask before step 7 whether to commit on the detached HEAD or leave the
  changes uncommitted.

## 2. Understand and size

Read the code the task touches and the project's `CLAUDE.md`/`AGENTS.md`. Ask what needs the user
(Questions).

The task is **too big** for quick-task when any of these holds: more than about 5 files to change, more
than one subsystem, a design choice with real trade-offs, a data or schema migration. Then ask:
"Switch to make-task (Recommended)" / "Continue as a quick task". On switch: invoke the `make-task`
skill with the task text plus a short summary of what step 2 found, and stop following this skill.

## 3. Plan

Write 3–7 bullets in chat: the files to change, the change in each, how it will be verified. Go on
without waiting for approval.

## 4. Implement

- A bug fix → first a test that reproduces the bug, then the fix.
- Any other change → a test only for a failure you can name that a user would see and nothing cheaper
  shows (lost or corrupted data, a race, a migration, an action on the wrong target, a broken contract).
  Never test labels, texts, menu contents, constants, versions, mock calls, or the same check once per
  field, flag or command. No new test is a fine outcome. A test the change breaks on purpose: update
  it, or delete it when it only restated the old value. The project's own test rules win.
- A path in the user's dirty paths must be changed → ask before editing it:
  "Edit it, keep it out of the commit (Recommended)" / "Edit it and commit the whole file, your edits
  included" / "Leave it alone".
- Keep the **task's paths**: every file this task created, changed or deleted.

## 5. Verify

Run the project's tests and linters for the touched code (from `CLAUDE.md`, `Makefile`, `package.json`,
`pyproject.toml`, `go.mod`, …). Fix failures the task caused. A failure the task did not cause, or one
that will not go green → ask: "Commit anyway, failure noted in the message" / "Leave uncommitted".

## 6. Review

One subagent (`Agent`, `general-purpose`, description "Review quick task"), read-only. Its prompt:

- the task text and the plan from step 3;
- the diff of the task's paths: `git diff HEAD -- <task's paths>` plus the full text of new files;
- the ask: find correctness bugs, missed edge cases, broken project rules, tests that do not test
  the change and tests that guard no failure a user would see; for each finding give file:line, what goes wrong in a concrete case, and severity
  (`must-fix` / `nit`); do not edit files.

Check each finding against the code. Fix the real `must-fix` ones and the cheap real nits, then run
step 5's checks again. One pass: no second review.

## 7. Commit

```bash
git add -- <task's paths>
git commit -m "<message>" -- <task's paths>
```

- Only the task's paths. Never `git add -A`, `git add .`, `git commit -a`; never stage a user's dirty
  path unless they chose "Edit it and commit the whole file".
- `git commit -- <paths>` commits those paths only, so whatever the user had staged stays staged and
  out of the commit.
- Message in the repository's style (`git log --oneline -10`): one subject line, a body only when the
  why is not obvious.
- No push, no rebase, no amend.

## 8. Report

The report is the user's whole picture of the task: they read it without having followed the work.
It has these parts, in this order, each in plain words:

1. **Problem** — what was wrong or missing and how it showed, in the user's terms (the symptom or the
   need, not the files).
2. **What was done** — the change in one or two sentences, then the files, one line each, and the
   commit sha.
3. **Why this way** — the approach taken and the reason; each alternative that was considered and why
   it lost; the assumptions made (Questions).
4. **Checked** — the tests and linters run, with their result; the review's findings fixed, and those
   rejected with the reason.
5. **Left** — what the task did not cover, and the user's dirty paths still uncommitted. Omit the part
   when both are empty.

## Run in an agterm companion

`--agterm` hands the task to a new Claude in a companion of this session and returns at once.

1. `AGTERM_SESSION_ID` empty → stop: `--agterm` needs agterm. Never run the task here instead.
2. Make the run directory and write the brief:

   ```bash
   t="${TMPDIR:-/tmp}"; d="${t%/}/quick-task/$(date +%Y%m%d-%H%M%S)-<slug>"; mkdir -p "$d" && echo "$d"
   ```

   `<slug>`: 2–4 lowercase words from the task, joined by `-`. `$d/brief.md` (Write tool) holds the task
   text as given, then what this conversation already established for it: the files involved,
   decisions the user made, constraints, what was ruled out. The companion knows nothing else.
3. Write `$d/run.zsh`:

   ```zsh
   cd '<toplevel>' && claude --permission-mode auto -n 'quick: <slug>' '/quick-task --brief <d>/brief.md'
   ```

4. Start the companion:

   ```bash
   agtermctl session new --parent "$AGTERM_SESSION_ID" --no-select --name "quick: <slug>" \
     --cwd '<toplevel>' --command "/bin/zsh -il $d/run.zsh"
   ```

   It prints the new session id. A failure → report the error and stop.
5. Tell the user: the companion's name and id, the brief's path, that it commits to the current branch
   of `<toplevel>`, and that editing the same files here meanwhile can clash with it.
