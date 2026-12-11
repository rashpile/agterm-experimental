# make-task: cut the orchestrator's context at the start of a run

## Why

The Analytics page (`mt serve`, `/analytics.html`, table "Phases") shows the size of the orchestrator's prompt at
the first message of each phase, median over the finished runs with session logs (2026-11 to 2026-12-11):

| Phase | Prompt at entry | Largest in the phase |
|---|---|---|
| Brainstorm | 105k | 174k |
| Plan | 181k | 220k |
| Execute | 221k | 275k |
| Review | 275k | 323k |
| Finalize | 323k | 333k |
| Completion | 334k | 345k |

The orchestrator carries 105k tokens before it asks the first brainstorm question, and every later turn reads
all of it again from the cache. The orchestrator is a median 38% of a run's session tokens.

## What to do

1. Measure what the 105k is made of before changing anything: the harness's own system prompt and tool list,
   the skills list, CLAUDE.md and memory, `SKILL.md` (1475 lines), the profile's files read at start, the output
   of `mt init` and `mt profile check`. Take one recent session log and attribute the first request.
2. Cut what make-task controls. Candidates to check against the measurement, not to assume:
   - parts of `SKILL.md` that only one phase needs, moved to `references/` and read when that phase starts;
   - companion files the orchestrator reads whole when a subagent is the one that needs them;
   - command output it prints into its own context that only the dashboard uses.
3. Leave what the harness adds (system prompt, tools, skills list): note its size in the result, it is not
   this task's to change.

## Done when

- The median prompt at Brainstorm entry is lower on the Analytics page over at least ten runs after the change,
  and the number before and after is in the commit message.
- No rule the run relies on is lost: the `SKILL.md` tests pass, and a rule moved to a reference is read at the
  phase that needs it.

## Notes

- The growth after the start (105k to 334k) is a separate question: this task is the starting size only.
- `metrics.json` has the numbers per run: `phases[].context_in` and `context_max`.

_Filed from a discussion with the user._
