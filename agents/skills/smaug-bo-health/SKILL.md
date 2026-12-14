---
name: smaug-bo-health
description: Use when a SMAUG user wants to evaluate the *internal health* of a Bayesian-optimization run — whether the optimizer's surrogate model is behaving well (lengthscales, exploration/exploitation balance, posterior-uncertainty collapse, numerical conditioning, noise floor, failure-region feedback) — and which exposed optimizer knob to turn. Reads bo_diagnostics.json via `smaug diagnose`, writes a physicist-friendly Markdown report, and hands off to smaug-resume-run to enact changes.
---

# SMAUG BO Health Evaluation

## Overview

Evaluate the **Bayesian-optimization internals** of a SMAUG run and tell the
user, in plain analytic language, whether the optimizer is behaving well and
**which exposed `optimizer:` knob to turn** if not. This is the BO-internals
specialist companion to `smaug-run-analysis` (which covers general run
progress, failures, throughput).

The evidence base is **`bo_diagnostics.json`**, written iteratively by the
orchestrator: it persists the fitted GP state (ARD lengthscales, noise,
outputscale), the retained acquisition value, and per-tick training-set
geometry — the things `smaug-run-analysis` explicitly *cannot* speak to because
"the trained GP is not persisted." When that file is present, this skill can
legitimately reason about lengthscales, posterior behavior, and conditioning.

Produce two things:

1. A **tight in-chat digest** (3-6 lines): headline severity, the single most
   important knob to turn, and the path to the full report.
2. A **full Markdown report** written OUTSIDE the run directory.

This skill is **read-only with respect to the run directory**: never write into
it, never mutate state, never resubmit or cancel jobs.

**Audience:** a physicist/mathematician with strong analytic instincts but
little BO experience. Every finding must name the BO mechanism in one sentence,
give the numeric evidence, and end in a concrete knob + direction. No unexplained
jargon. Cross-reference `docs/surrogate_model.md` for the mechanisms.

**Field & formula reference:** `reference/bo-health-schema.md` — the
`bo_diagnostics.json` schema and every diagnostic formula/threshold. Read it for
detail; do not re-derive from SMAUG source.

## Invoke the library, do not re-derive

The analysis math lives in `smaug.reporting.bo_health` and is exposed as a CLI
command. **Run it, don't reimplement it:**

```
smaug diagnose --run-dir <dir> --json
```

This emits the structured `BoHealthReport` (diagnostics A-G, each with
`severity`, `evidence`, `intuition`, and a `recommendation` mapped to an exposed
knob). Parse that JSON and render the narrative. For a quick human-readable
dump, omit `--json`; to write directly to a file, add `--out <path>`.

If the CLI is unavailable for some reason, read `bo_diagnostics.json` directly
and apply the formulas in `reference/bo-health-schema.md`.

## Checklist

Create one todo per phase:
- [ ] Phase 0 — Locate run dir + report output location
- [ ] Phase 1 — Run `smaug diagnose --json`; check for degraded mode
- [ ] Phase 2 — Interpret diagnostics A-G into a narrative
- [ ] Phase 3 — Write report file + emit digest

## Workflow

### Phase 0 — Locate run dir + report output location
- The user provides a path: either a workspace root OR a specific run directory.
  A run directory contains BOTH `status.json` and `job_registry.json`.
- If several run dirs exist, list them with `run_id` + state and ask which;
  default to the most recent by `run_id` timestamp.
- Report output directory defaults to `./smaug_reports/` (create if missing);
  it MUST be outside the run directory.

### Phase 1 — Run diagnose; check for degraded mode
- Run `smaug diagnose --run-dir <dir> --json` and parse the report.
- If `degraded: true`, `bo_diagnostics.json` is absent (legacy or aborted-early
  run). **Say so explicitly**, fall back to the data-only heuristics of
  `smaug-run-analysis`, and recommend resuming the run so it emits diagnostics
  for GP-aware health. Do NOT invent lengthscale/posterior claims in this mode.
- If `headline` mentions the Sobol/init phase, there are no GP fits yet — report
  that lengthscale-based diagnostics are pending.

### Phase 2 — Interpret diagnostics A-G
For each diagnostic in the report, translate into the reader's language:
1. The **mechanism** in one sentence (use the `intuition` field, tie to
   `docs/surrogate_model.md`).
2. The **numeric evidence** (from `evidence`) — state actual numbers: fitted
   lengthscales vs. the expected-distance baseline `r_d`, acquisition trajectory,
   Cholesky retries, standardized metric gaps, failure-proximity fractions.
3. The **exact knob + direction** (from `recommendation`): e.g. "shorten
   `optimizer.model.lengthscale_prior.median` to 0.4 with `confidence: 2.0`."

Diagnostics (full detail in `reference/bo-health-schema.md`):
- **A. Lengthscale scale** vs. expected-distance baseline — over/under-smoothing.
- **B. ARD anisotropy** — which parameters the optimizer actually searches.
- **C. Posterior-uncertainty collapse** vs. healthy convergence.
- **D. Conditioning** — numerical stability (jitter vs. noise-floor).
- **E. Noise-floor appropriateness** — resolution near the optimum.
- **F. Failure-region feedback** — proposals drawn into failed regions.
- **G. Acquisition-optimizer effort** — restarts/raw_samples on spiky surfaces.

### Phase 3 — Write report file + emit digest
- Write the full report (sections below) to the Phase-0 output path.
- Reply in chat with the tight digest, ending with the report file path.

## Report Sections

Sections self-include based on the data:

1. **Run identity & mode** — run_id, goal, dim, params; GP-aware vs. degraded.
2. **Headline** — worst severity + the single highest-leverage knob to turn.
3. **Diagnostics A-G** — one subsection each: mechanism, evidence numbers,
   severity, and the concrete knob/direction. Omit or mark "pending" any that
   have no GP fit yet.
4. **Prioritized recommendations** — severity-ordered list, each tied to a real
   operation (`resume` / `resume-backend` with an `optimizer:` override, or a
   `space` change). Where useful, emit the minimal override run-spec snippet.
5. **Caveats** — degraded mode, small-sample caution, soft signals marked soft.

## Enacting recommendations

Every recommendation resolves to a concrete operation the user has. To enact a
change, hand off to **`smaug-resume-run`**, which builds the minimal override
run-spec (the `optimizer:` block deep-merges on resume) and launches
`resume` / `resume-backend`. Emit the suggested override snippet, e.g.:

```yaml
optimizer:
  model:
    lengthscale_prior:
      median: 0.4
      confidence: 2.0
```

## Principles

- Prefer `bo_diagnostics.json` (GP-aware). State clearly when degrading.
- Name the BO mechanism for every finding; tie it to `docs/surrogate_model.md`.
- Every flag ends in a **specific exposed knob and direction** — never "tune
  your priors."
- Reach for `cholesky_jitter` before `noise_floor` for conditioning problems
  (they are different: jitter is numerical, noise_floor is a modeling choice).
- State evidence with numbers (fitted `ell` vs. `r_d`, acquisition trend,
  retries, standardized gaps).
- Mark soft/heuristic signals as soft (especially G).
- Never modify the run directory.

## Common Mistakes

- Claiming lengthscale/posterior health in **degraded mode** (no
  `bo_diagnostics.json`) — you have no GP state; say so and fall back.
- Recommending raising `noise_floor` to fix a **conditioning** problem — that's
  the classic mistake; raise `cholesky_jitter` first (diagnostic D).
- Recommending a knob that isn't in the `optimizer:` schema, or a new acquisition
  / kernel (the reduced RBF + qLogNEI design space stands — there is no selector).
- Treating diagnostic G (acqf effort) as high-leverage — it is secondary to
  fixing the lengthscale prior (diagnostic A).
- Writing the report INTO the run directory — it must go to `./smaug_reports/`.
- Forgetting the report file path at the end of the in-chat digest.
