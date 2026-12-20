# Stage 7: learning feasibility from failed evaluations

**Technical reference:**
`dev_plans/unknown_binary_constraints_implementation_brief.md` (the brief).
The brief's modeling decisions stand:
- failed objectives are never imputed;
- each failure stage gets its own classifier;
- feasibility is a soft weight on acquisition;
- the weighting is done in the log domain, with qLogNEI;
- `q=1` comes first.

This document splits the work so it can proceed **now, independently of the
Ax decision (gate G1)**, as work packages B1 and B2 of track B
(`00_overview.md`, "Parallel tracks").

## For the developer already implementing the brief

Your work carries over to the Ax engine. The brief's suggested interfaces,
`predict_probability(X)`, `build_constraint_training_sets(records)`,
`fit_binary_constraint_model(...)` and
`build_feasibility_weighted_acquisition(objective_acqf, ...)`, are **BoTorch
level**. They wrap any `AcquisitionFunction`, and Ax's modular BoTorch accepts
a custom `botorch_acqf_class` (seen in Ax's `modular_botorch` tutorial,
2026-12-20). Only the single call site that builds the acquisition differs
between engines. To keep your work portable, and out of track A's way:

1. **Put all code in a new package, `src/smaug/feasibility/`** (contract K2),
   not inside `agents/async_simoptagent.py`. Track A is taking that file apart
   in stage 3.
2. **Take plain records as input, not SMAUG's internal classes.** An
   `EvaluationRecord` is a frozen dataclass: normalized `x`, final status, and
   an optional metric. A small adapter builds these from SMAUG's records
   (today `TrialRecord` and `JobInfo`, later `CampaignSnapshot`). Nothing in
   the package imports `smaug.agents`.
3. **Wire it in with one guarded call site** (B2): about 10 lines in
   `_propose_one` that wrap the existing `qLogNoisyExpectedImprovement`. When
   track A moves the BO code into `BoTorchPolicy`, this call site moves with
   it. When B5 brings in the Ax engine, it becomes the `botorch_acqf_class`
   wrapper.
4. **Expose no user settings** (see Settings, below), and keep the training
   constants in one module.

If code already exists in other places, moving it into this layout is the
first task of B1, and is worth doing before more is built on it.

## Goal

Stop SMAUG from repeatedly proposing candidates where the workflow tends to
fail. It learns the probability that a candidate succeeds at each failure
stage, from all attempted evaluations, and weights the acquisition by it,
automatically.

## How SMAUG's failure statuses map to feasibility stages

| Status | Stage that failed | Used as a label? |
|---|---|---|
| `SETUP_FAIL` | setup | yes: setup = 0 |
| `SUBMIT_FAIL` | infrastructure (the scheduler or submit tool) | **no**: not caused by the parameters |
| `SIMULATION_FAIL` | the simulation itself | yes: simulation = 0, given setup = 1 |
| `METRIC_FAIL` | postprocess, or a non-finite metric | yes: metric = 0, given setup = 1 and simulation = 1 |
| `COMPLETED` (with a finite metric) | none | positive for every stage |
| `CANCELLED` | none (a stop) | **no** |

**Decision to confirm (OQ-07.1): three conditional stages** (setup, then
simulation, then metric), extending the brief's two. Following the brief's
rule, a stage is only labeled when the stages before it succeeded.

```text
log alpha(x) = log alpha_obj(x)
             + sum_stages log clamp(P(stage ok | earlier ok, x))
```

A stage with no failures yet contributes nothing (`log 1`), so a campaign with
no failures behaves **exactly** as today.

## Settings (user-experience goal, P2)

- **On by default, with nothing to configure.** Feasibility learning switches
  on by itself once a stage has enough labeled examples, including at least one
  failure. The setup skill doesn't raise it.
- **Internal constants,** in `src/smaug/feasibility/constants.py`: the
  probability floor, the minimum training points, the classifier steps,
  learning rate and inducing points, warm start, and the per-stage exponents.
  The values follow the brief, and are changed only by developers with
  benchmark evidence.
- **One optimizer override in the run spec:**
  `optimizer.feasibility.enabled: false`. Manual users can set it in their run
  spec, like the other `optimizer:` overrides. It's documented in the run-spec
  reference, deep-merged on resume, and recorded in contract K5. On the agent
  path, `smaug-bo-health` proposes it when diagnostic H recommends it, or when
  the user asks.

## Plain-text state (P1)

The labels are derived entirely from the statuses in `job_registry.json`, so
no new state files are needed. Summaries go into each tick of
`bo_diagnostics.json` (see Diagnostics).

## Work packages

### B1, stage 7a: the engine-agnostic feasibility core (can start now)

- `src/smaug/feasibility/` contains:
  - `records.py`: `EvaluationRecord` and the adapter from SMAUG's records;
  - `training_sets.py`: the label sets per stage;
  - `models.py`: one variational GP classifier per stage (Bernoulli
    likelihood, `SingleTaskVariationalGP`, which exists in BoTorch 0.18.1),
    with the brief's startup behavior;
  - `acquisition.py`: the log-domain weighting wrapper around any log
    acquisition function, `q=1`, with no double input transform;
  - `constants.py`.
- **Merge K2 first:** the package's public signatures and docstrings, with
  stub bodies, so tracks A and C can see the shape.
- **Tests:** the brief's unit tests (data partitioning, the probability
  helper, the acquisition wrapper, classifier behavior), plus the
  `SUBMIT_FAIL`/`CANCELLED` exclusion and the three-stage conditioning. No
  test imports `smaug.agents`.

### B2, stage 7b-1: wiring into the current BoTorch pipeline (ships in 0.3)

- One guarded call site in `_propose_one` wraps qLogNEI with the feasibility
  weighting when any stage is active.
- The "no valid objective yet" path from the brief: when every attempt so far
  has failed, propose by maximizing joint feasibility and its uncertainty,
  instead of drawing Sobol points blindly. The Sobol initial phase keeps its
  redraw-on-failure behavior.
- Diagnostics (below), and a benchmark on the current pipeline.

### B5, stage 7b-2: moving the call site into `AxPolicy` (after B4)

- If G1 is go, the wrapper becomes the `botorch_acqf_class` (or wraps it)
  inside `AxPolicy`. The feasibility models are trained by SMAUG from the
  snapshot, not by Ax.
- If G1 is no-go, B5 is just carrying the call site over in A1's move to
  `BoTorchPolicy`, and nothing else.
- Re-run B2's benchmark: the results should match within noise.

### With multi-objective (B6)

The same wrapper applies to qLogNEHVI. It's written against "any log-domain
acquisition function", and B6 re-tests it.

## Diagnostics

- **Each tick's record** in `bo_diagnostics.json` gets a `feasibility` block:
  per stage, the label counts, whether it's active, a fit summary, and the
  predicted feasibility at the chosen candidate.
- **`bo_health`:**
  - extend diagnostic **F** (failure-region feedback) with the classifiers'
    predictions;
  - add diagnostic **H**, a calibration check comparing predicted feasibility
    with the outcomes of later trials. It recommends an action in plain
    language: more exploration through a resume, or, as a last resort, the
    `optimizer.feasibility.enabled: false` override.
- **Skills:** `smaug-bo-health` and `smaug-run-analysis` explain these in
  plain terms, for example: "SMAUG has learned that the setup step tends to
  fail when x1 is large, and is steering away from it."

## Verification

- **Benchmark** (CSV in `benchmarks/results/`), over 20 seeds, on toy problems
  with a known infeasible region for each stage, plus one with none:
  - clearly fewer proposals in infeasible regions than with the feature off;
  - simple regret no worse;
  - with no failures, candidates identical to the feature off.
- The brief's acceptance criteria are all met.
- An end-to-end toy run with an injected setup-failure region shows the effect
  in `bo_diagnostics.json` and in `smaug diagnose`.
- The full suite and the e2e tests pass on 2-CPU Linux.

## Risks

These are the brief's "expected initial limitations": calibration with little
data, stages trained independently, `q=1` only, and no guarantee of safety.
All are documented in `docs/surrogate_model.md`.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-07.1 [OPEN]** Should there be three feasibility stages (setup, simulation,
  metric), or the brief's two?
  - *Recommendation:* Three, because SMAUG already records `SIMULATION_FAIL`
    separately.
  - *Decision:* _(unanswered)_
- **OQ-07.2 [OPEN]** Should the run-spec override
  `optimizer.feasibility.enabled: false` exist, or should there be no switch at
  all?
  - *Recommendation:* Keep it. It follows the same pattern as the other
    `optimizer:` overrides (decided in OQ-00.4).
  - *Decision:* _(unanswered)_
- **OQ-07.3 [OPEN]** Should a hard feasibility threshold (the brief's "later"
  option) wait for a real request?
  - *Recommendation:* Yes.
  - *Decision:* _(unanswered)_
- **OQ-07.4 [OPEN]** How far along is the constraints implementation, and where
  does its code live today? This decides whether B1 starts with the move into
  `src/smaug/feasibility/`.
  - *Recommendation:* Ask the developer for a short status note, and do the
    move before more is built on it.
  - *Decision:* _(unanswered)_

## Exit criteria

- **B1:** contract K2 is merged; the brief's unit tests pass; nothing in the
  package imports `smaug.agents`.
- **B2:** on by default, with no user settings; the benchmark passes; with no
  failures, behavior is unchanged; diagnostics F and H work.
- **B5:** the same benchmark results on the engine G1 selects.
