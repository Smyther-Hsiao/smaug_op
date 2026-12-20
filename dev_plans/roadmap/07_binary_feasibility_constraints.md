# Stage 7: learning feasibility from failed evaluations

**Technical reference:**
`dev_plans/unknown_binary_constraints_implementation_brief.md` (the brief).
This document covers how the brief fits SMAUG's new architecture and the P1
and P2 principles. The brief's modeling decisions stand:
- failed objectives are never imputed;
- each failure stage gets its own classifier;
- feasibility is a soft weight on acquisition;
- the weighting is done in the log domain, with qLogNEI;
- `q=1` comes first.

## Goal

Stop SMAUG from repeatedly proposing candidates where the workflow tends to
fail. It will learn the probability that a candidate succeeds at each failure
stage, from all attempted evaluations, and weight the acquisition by it. This
must work with the stage 6 engine, or with BoTorch directly if gate G1 is
no-go.

## How SMAUG's failure statuses map to feasibility stages

SMAUG already records the *cause* of every failure. This is what the Aug 2026
failure-status work was for:

| Status | Stage that failed | Used as a label? |
|---|---|---|
| `SETUP_FAIL` | setup | yes: setup = 0 |
| `SUBMIT_FAIL` | infrastructure (the scheduler or submit tool) | **no**: not caused by the parameters, so excluded |
| `SIMULATION_FAIL` | the simulation itself | yes: simulation = 0, given setup = 1 |
| `METRIC_FAIL` | postprocess, or a non-finite metric | yes: metric = 0, given setup = 1 and simulation = 1 |
| `COMPLETED` (with a finite metric) | none | positive for every stage |
| `CANCELLED` | none (a stop) | **no**: excluded, with any reason |

**Decision to confirm (OQ-07.1): three conditional stages** (setup, then simulation,
then metric), extending the brief's two. `SIMULATION_FAIL` exists in SMAUG
and has its own causes, such as a solver diverging, which are different from
setup or metric failures. Following the brief's rule, a stage is only labeled
when the stages before it succeeded.

```text
log alpha(x) = log alpha_obj(x)
             + sum_stages log clamp(P(stage ok | earlier ok, x))
```

A stage with no negative labels yet contributes nothing (`log 1`), so a
campaign with no failures behaves exactly as today.

## Fit with the principles

- **P1:** the labels are derived entirely from `job_registry.json` statuses,
  which are already persisted. No new state files are needed. The classifier
  summaries go into the `bo_diagnostics.json` ticks (see Diagnostics).
- **P2:** feasibility is **part of the policy, not an option.** It switches on
  automatically once a stage has at least `min_training_points` labeled
  examples, including at least one failure. The exposed settings are kept to a
  minimum, under the `optimizer:` block for consistency:

  ```yaml
  optimizer:
    feasibility:
      enabled: true            # off switch for troubleshooting; default on
      probability_floor: 1.0e-9
      min_training_points: 4
  ```

  The classifier training settings from the brief (steps, learning rate,
  inducing points, warm start) and the per-stage exponents stay **internal
  constants**. They can be raised to settings later if real campaigns need
  them.

## Design

- **Classifiers** (`src/smaug/core/feasibility.py`):
  - A variational GP classifier per stage, with a Bernoulli likelihood,
    following the brief's preferred option (`SingleTaskVariationalGP`, or a
    project-owned `ApproximateGP` adapter, whichever works with the pinned
    BoTorch).
  - Inputs are normalized to `[0,1]^d` with the same codec as the objective
    model.
  - The brief's startup behavior applies when only one class has been seen.
- **Acquisition wrapper:** it adds the log probabilities to the wrapped log
  acquisition value, with `q=1`. It must not double-transform inputs; the
  brief's warning applies.
- **Where it plugs in:**
  - **Gate G1 go:** inside `AxPolicy`, at the hook spike Q5 confirmed (a
    custom acquisition class or wrapper). The classifiers are trained by
    SMAUG from the snapshot, not by Ax.
  - **Gate G1 no-go:** inside `BoTorchPolicy._propose_one`, around the
    existing `qLogNoisyExpectedImprovement`.
- **No valid objective yet** (every attempt so far failed): follow the brief's
  "no valid objective yet" section. Propose by maximizing the joint
  feasibility probability and its uncertainty, instead of drawing Sobol points
  blindly. The Sobol initial phase keeps its redraw-on-failure behavior.
- **Multi-objective (stage 8):** the same log-domain weighting wraps qLogNEHVI.
  The wrapper is written against "any log-domain acquisition", so this is
  tested once more in stage 8.

## Diagnostics

- **Each tick's record** in `bo_diagnostics.json` gets a `feasibility` block:
  per stage, the label counts, whether its classifier is active, a fit
  summary, and the predicted feasibility at the chosen candidate.
- **`bo_health`:**
  - extend diagnostic **F** (failure-region feedback) to use the classifiers'
    predictions;
  - add diagnostic **H**, a calibration check comparing predicted feasibility
    with observed outcomes for later trials, with a recommendation such as
    "classifier overconfident: more Sobol points" or "disable for this run".
- The `smaug-bo-health` and `smaug-run-analysis` skills explain the new
  fields.

## Steps

1. **Data partitioning** from snapshots into stage label sets. Unit tests from
   the brief's "data partitioning" section, plus the `SUBMIT_FAIL` and
   `CANCELLED` exclusion.
2. **Classifier and probability helper.** The brief's classifier-behavior and
   probability tests.
3. **Acquisition wrapper:** the brief's wrapper tests (log domain,
   differentiability, `q=1`, no double transform).
4. **Integration** at the stage 6 hook (or in `BoTorchPolicy`), plus the "no
   valid objective yet" path.
5. **Diagnostics,** `bo_health` F and H, and the skills.
6. **Benchmark:** toy problems with known infeasible regions, one per stage,
   plus one with none.

## Verification

- **Benchmark** (CSV in `benchmarks/results/`), over 20 seeds:
  - The proportion of proposals falling in known-infeasible regions goes down
    clearly compared with feasibility off.
  - Simple regret is no worse.
  - With no failures, the candidates are identical to stage 6's, exactly.
- The brief's acceptance criteria are all met.
- The full suite, the harness and the e2e tests pass. A toy e2e run with an
  injected setup-failure region shows the effect in `bo_diagnostics.json`.

## Risks

These are the brief's "expected initial limitations", carried over:
- Calibration with little data.
- The stages are trained independently.
- `q=1` only.
- No guarantee of safety.

All are documented in `docs/surrogate_model.md`.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-07.1 [OPEN]** Should there be three feasibility stages (setup, simulation,
  metric), or the brief's two?
  - *Recommendation:* Three, because SMAUG already records `SIMULATION_FAIL` separately.
  - *Decision:* _(unanswered)_
- **OQ-07.2 [OPEN]** Should the settings live under `optimizer.feasibility`, or at the
  top level as the brief's `binary_constraints:`?
  - *Recommendation:* `optimizer.feasibility`, for consistency.
  - *Decision:* _(unanswered)_
- **OQ-07.3 [OPEN]** Should a hard feasibility threshold (the brief's "later" option)
  wait for a real request?
  - *Recommendation:* Yes.
  - *Decision:* _(unanswered)_

## Exit criteria

- The benchmark passes.
- Diagnostics F and H work.
- With no failures, behavior is unchanged.
- The brief's acceptance criteria are met.
