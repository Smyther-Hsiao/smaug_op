---
name: smaug-run-analysis
description: Use when a SMAUG user wants to analyze, review, or get a status report on an optimization run — reading status.json, job_registry.json, run_spec.json, and events.log from a run directory to report progress, diagnose failures/stagnation/boundary-sticking, assess confidence in the optimum, and suggest next steps. Emits a brief in-chat digest and writes a full Markdown report file.
---

# SMAUG Run Analysis

## Overview

Inspect a SMAUG optimization run directory and tell the user how the run is
going (if live) or how it finished (if complete). Read the persisted state
files — `status.json`, `job_registry.json`, `run_spec.json`, and
`events.log` — reason over them, then produce two things:

1. A **tight in-chat digest** (3-6 lines) with the key takeaways.
2. A **full Markdown report file** written OUTSIDE the run directory, referenced
   by path from the digest.

This skill is **read-only with respect to the run directory**: never write
into it, never mutate run state, never resubmit or cancel jobs. The only file
it writes is the report, in a separate output location.

> For **BO-internal health** (fitted lengthscales, exploration/exploitation
> balance, posterior-uncertainty collapse, numerical conditioning), use the
> `smaug-bo-health` skill instead — it reads the persisted GP state in
> `bo_diagnostics.json` and maps findings to specific `optimizer:` knobs. This
> skill stays the general run reviewer and deliberately avoids GP-based claims.

**Field reference:** `reference/analysis-schema.md` — exact schemas for all
four files, JobStatus values, normalization formulas, and heuristic
thresholds. Read it for field-level detail; do not re-derive from SMAUG source.

## Output Contract

**In-chat digest (3-6 lines):** run state + progress; best result; the single
most important flag (e.g. boundary-sticking or high failure rate); confidence
level; the top next step; then the path to the full report. Keep it terse —
the file holds the detail.

**Full report file:** written to `./smaug_reports/analysis_<run_id>_<writetime>.md`
by default (or a user-specified path), always OUTSIDE the run directory. It
contains the 9 report sections below.

## Checklist

Create one todo per phase:
- [ ] Phase 0 — Locate run dir + report output location
- [ ] Phase 1 — Load core state
- [ ] Phase 2 — Compute the six takeaways
- [ ] Phase 3 — Write report file + emit digest

## Workflow

### Phase 0 — Locate run dir + report output location
- The user provides a path: either a workspace root OR a specific run
  directory. A run directory is any directory containing BOTH `status.json`
  and `job_registry.json` (see reference "Run directory layout").
- Discover run dirs under the given path. If exactly one, use it. If several,
  list them with `run_id` and state (running/finished), and ask which — default
  to the most recent by `run_id` timestamp. If none, report that clearly and
  stop.
- Determine the report output directory (default `./smaug_reports/`; create it
  if missing). It MUST be outside the run directory — never write the report
  into the run dir.

### Phase 1 — Load core state
- Full-read `status.json` and `run_spec.json` (both small).
- For `job_registry.json`: gauge size first (count entries / statuses with a
  search) before reading; on large registries read in a targeted way rather
  than dumping everything into context.
- Optionally tail recent `events.log` lines for the timeline; never full-dump a
  large log.
- Determine live vs finished from `status.json.done`, plus `stopped` /
  `interrupted` / `finished_at` and the presence of `active_jobs`. Adapt the
  report's wording and which sections apply.

### Phase 2 — Compute the six takeaways
Use the formulas/thresholds in `reference/analysis-schema.md`.

1. **Failure taxonomy & clustering.** Bucket all trials
   (`active_jobs`+`completed_jobs`) by `status`. Apply the success/failure rule
   (a `COMPLETED` trial with `metric_value: null` is a FAILED trial). Report
   `CANCELLED` separately by `cancel_reason` (`user` / `orchestrator_walltime`
   are benign — do not count as optimization failures). Group recurring
   `error_message` strings. Check whether failures cluster in a region by
   comparing normalized params of failed vs successful trials.
2. **Boundary-sticking.** Normalize each trial's raw `params` against
   `run_spec.space`. Flag a param when the best trial and/or a majority of
   recent completed trials sit within `eps` of 0 or 1 → suggest widening that
   bound in that direction. Soft signal.
3. **Stagnation / convergence.** Order completed trials by `submit_time`; build
   a goal-aware best-so-far trace. Flag stagnation if no improvement over the
   last `N` completed trials. Distinguish healthy convergence (tight clustering
   near a good metric) from premature collapse (tight clustering, poor metric,
   little exploration).
4. **Best-so-far progression.** Time-ordered improvement trace; separate the
   Sobol-init phase (first `init_batch_size` trials) from the BO phase where
   inferable. Report compactly (trial idx → metric milestones).
5. **Confidence in optimum (model-free, qualitative).** Combine neighbor
   density near best, metric gap best→runner-ups, budget fraction, space
   coverage, and whether best is on a boundary. Emit low/medium/high per the
   reference rubric. ALWAYS caveat: the trained GP is not persisted, so this is
   a data-only heuristic.
6. **Timing & throughput health.** From `submit_time`/`start_time`/`end_time`:
   queue wait, run durations, in-flight vs `max_concurrent_jobs`. Flag
   starvation (in-flight ≪ target while budget remains) or stalls (jobs RUNNING
   far longer than peers).

### Phase 3 — Write report file + emit digest
- Write the full 9-section report (below) to the output path from Phase 0.
- Then reply in chat with the tight digest, ending with the report file path.

## Report Sections

Sections self-include based on the data:

1. **Run identity & state** — run_id, setup tool, goal; live/finished/stopped/
   interrupted/errored; `finished_at` if present.
2. **Progress** — completed / in-flight / failed vs `total_evals`; % of budget;
   Sobol-init vs BO phase.
3. **Best result** — `best_metric` + `best_params`; flag if best sits on a
   boundary.
4. **Best-so-far progression** — compact improvement trace.
5. **Failure analysis** — taxonomy, rates, recurring error messages,
   clustering; benign cancellations noted separately. If zero failures, one
   line saying so.
6. **Parameter diagnostics** — per-param boundary-sticking + stagnation/
   convergence signals.
7. **Confidence in optimum** — low/medium/high with the drivers and the GP
   caveat.
8. **Throughput & health** — timing, in-flight vs target, starvation/stall
   flags. Trim for finished runs.
9. **Recommended next steps** — concrete, prioritized, tied to real SMAUG
   operations (`resume` with space changes, `stop`, widen bounds, increase
   budget/concurrency).

## Principles

- Keep the in-chat digest tight and ALWAYS end it with the report path; the
  file holds the detail.
- State evidence with numbers (trial counts, normalized distances, metric
  gaps).
- Mark soft signals as soft. Boundary/stagnation flags are heuristics, not
  proofs.
- Never invent GP or statistical certainty — the surrogate is not persisted.
- Tie every recommendation to an operation the user actually has: `resume` with
  a space change, `stop`, widen a bound, raise `total_evals`/concurrency.
- Never modify the run directory.

## Common Mistakes

- Dumping a huge `job_registry.json` into context instead of gauging size and
  reading in a targeted way.
- Counting a `COMPLETED` trial with `metric_value: null` as a success — it is a
  FAILED trial.
- Counting benign `CANCELLED` (`user` / `orchestrator_walltime`) as
  optimization failures.
- Claiming GP-based / posterior-variance confidence — the GP is not persisted;
  confidence is a data-only heuristic. (For GP-aware health, defer to
  `smaug-bo-health`, which reads the persisted `bo_diagnostics.json`.)
- Writing the report file INTO the run directory — it must go to the separate
  output location.
- Forgetting to include the report file path at the end of the in-chat digest.
