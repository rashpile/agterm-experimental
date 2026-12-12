# make-task: decide whether the task agents stay on Sonnet

## Why

Since 2026-12-12 the `default` profile runs the "Execute task" agents on Sonnet 5.5
(`phases.exec.task_model: sonnet` in `~/.config/make-task/profiles/default/profile.md`); the orchestrator, the
plan reviewer, the fixers and the finalizer stay on the session's model. It is an experiment, not a decision.

The numbers it was started from, over 131 runs on Opus 5.5: the task agents are a median $10.9 of a $30 run
(35%), one review round costs $4.2. Sonnet is half the price per token, so about $5.5 a run if the agents
spend the same tokens, and one more review round in a run takes most of that back.

## When

After 10 to 15 finished runs with the setting, a few days from 2026-12-12. Fewer than ten: wait.

## What to do

1. Check the setting works: on the Analytics page (`mt serve`, `/analytics.html`), table "Agents", the row
   "Execute task N" shows `sonnet-5-5` for the runs after 2026-12-12. If it still shows the session's model,
   the instruction in `SKILL.md` (Subagent prompts, Exec step 4) is not followed: fix that first.
2. Compare inside one project (the project filter; foxytabs has the most runs), the runs with Sonnet task
   agents against the Opus runs before them:
   - cost of a run, and tokens per changed line;
   - the first review round's critical and major findings;
   - review rounds to the end, and the share of the diff rewritten in review;
   - share of runs that finished clean;
   - for the task agents: tokens and turns per launch, tokens before the first edit, failed tool calls.
3. Read three or four of the Sonnet runs' review reports: are the findings of a kind Opus did not leave
   (the plan not followed, a step skipped, tests weakened)? The numbers do not show that.

## Decide

- Rounds and gating findings did not grow: keep Sonnet, and write the comparison into the commit message of
  whatever changes next (the template's default, or nothing).
- They grew by about half a round a run or more: the saving is gone; remove `task_model` from the profile.
- In between or under ten runs: say so and wait for more runs.

## Notes

- The comparison is observational: the tasks differ. The same change landed with the "code map" plan template
  (2026-12-11), which also aims at the task agents' cold start, so the two effects overlap; the chart "Before
  the first edit" shows the cold start on its own.
- The Analytics page colours a run by the orchestrator's model, not the task agents': use the Agents table and
  the date to tell the runs apart, or add the task agents' model to `metrics.json` as a field of the run.

_Filed from a discussion with the user._
