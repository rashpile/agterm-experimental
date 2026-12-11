# make-task: run the plan reviewer at a lower effort

## Why

From the Analytics page (table "Agents"), over the runs with session logs up to 2026-12-11:

- "Review plan" ran 145 times at a mean 377k input-equivalent tokens and 26 turns, about what one "Execute
  task" agent costs (341k).
- 62% of its output tokens are thinking. The other agents are at 12 to 34%.
- It runs on Opus 5.5 (`plan_reviewer_model: opus`) at the session's effort: high in 123 launches, xhigh in 15,
  medium in 7.

Nothing measured so far says what this spend buys: the plan reviewer's findings are not in `metrics.json`.

## What to do

1. Find how the reviewer's effort is set today. Its model comes from the agent file's frontmatter
   (`companions/planning/agents/plan-review.md`); check whether the frontmatter or the way `SKILL.md` launches it
   can carry an effort, and where a profile would override it.
2. Record what the reviewer finds, so a cheaper setting can be judged: the number of findings by severity and
   how many of them changed the plan, in the run's state and in `metrics.json` (bump `METRICS_SCHEMA`).
3. Lower the effort one level (high to medium) for the reviewer only, as a profile setting with the current
   behaviour as the fallback.
4. Compare over at least ten runs each: tokens per launch, thinking share, findings that changed the plan, and
   downstream the first review round's gating findings and the share of the diff rewritten in review.

## Done when

- The reviewer's effort is a setting of the profile, documented in `references/profiles.md`.
- The comparison is written into the commit message or the task, with the decision: keep the lower effort,
  go back, or try the next level.

## Notes

- The comparison is observational: the tasks differ between the two periods. Ten runs is a floor, not proof.
- The 15 xhigh launches follow the session's effort; if the reviewer gets its own setting they stop doing so.

_Filed from a discussion with the user._
