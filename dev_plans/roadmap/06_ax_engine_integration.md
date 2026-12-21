# Stage 6: an Ax/BoTorch engine behind SMAUG's policy

> **Work package B4** (track B, after G1 and G2). It implements contract K1. See
> `00_overview.md`, "Parallel tracks".

**Precondition:** gate G1 is "go" or "partial". Update this document from the
spike report (`05_ax_spike_report.md`) before starting. The Ax API *names*
used here exist in Ax 1.3.1 and its main branch **(verified 2026-12-20, source and
tutorials)**. They include `Client.configure_experiment`,
`configure_optimization`, `attach_trial`, `complete_trial`,
`mark_trial_failed`, `get_next_trials`, `predict`, `save_to_json_file` and
`set_generation_strategy`, plus the modular-BoTorch names listed in
`05_ax_spike.md` Q2. Their *behavior* in SMAUG's setting is what the spike
shows. `attach_trial` needs a value for every search-space parameter, which
matters when a resume adds a parameter.

## Goal

Replace SMAUG's own candidate-generation internals with an `AxPolicy` that
implements stage 3's `OptimizerPolicy` boundary. Reach parity on
single-objective problems, keep P1 and P2, and set up the foundation stages 7
and 8 build on.

## Scope

In scope:
- `AxPolicy`.
- Mapping the `optimizer:` configuration.
- Diagnostics extraction.
- Benchmarking for parity.
- A deprecation path for the old code (`BoTorchPolicy`).

Out of scope:
- Feasibility constraints (stage 7) and multi-objective (stage 8). `AxPolicy`
  must leave clear hooks for both.

Not changed: tool contract, run directory and file schemas, CLI, and the
`status.json` fields (`best_metric`, `best_params` and the rest).

## Design

### State: SMAUG's records are the truth, and the Ax experiment is derived from them

- On each `propose(snapshot, n)`, `AxPolicy` builds or updates an in-memory
  Ax experiment from the snapshot:
  - the search space, from the run spec's `space`;
  - one optimization config (one objective with its `goal` direction);
  - every trial attached with its parameters and status:
    - `COMPLETED` trials with their metric;
    - failed trials marked failed;
    - in-flight trials marked running, which makes them pending points.
- Across ticks within one process the experiment may be **cached and updated
  incrementally**, as a performance choice. It is always **rebuilt from the
  records** after a resume, so nothing about Ax needs to persist.
- **Optional debug snapshot:** an `ax_snapshot.json` written with Ax's JSON
  encoder, when `diagnostics.ax_snapshot: true`. It is never read back by
  SMAUG.

### The fixed generation policy (P2)

Built in SMAUG code, never from user choice:

| Phase | Method |
|---|---|
| Initial design | Scrambled Sobol (seeded by `optimizer.sobol.seed`), until `init_batch_size` trials have *succeeded*. Today's redraw-on-failure behavior is kept. |
| Model-based phase | BoTorch through Ax's modular generator: `SingleTaskGP` with an RBF-ARD kernel and SMAUG's lengthscale prior, a Gaussian likelihood with SMAUG's noise floor and initial noise, and qLogNEI with `q=1`, `X_pending` from running trials, and SMAUG's `optimize_acqf` options. |

The `gpytorch.settings` knobs (`cholesky_jitter`, `cholesky_max_tries`) are
applied around candidate generation, as today.

**No Ax automatic model selection** is used, and Ax's generation-strategy
choices are not exposed to users.

### Mapping the configuration

The `optimizer:` fields are the run spec's **optimizer overrides** (P2, and K5
in stage 10). Manual users may set them by hand, and the agent path proposes
them only on a `diagnose` recommendation or a user's request. Because manual
users depend on them directly, **every field keeps working, or gets an
explicit deprecation**: a table (filled in from spike Q3) maps every field
onto `AxPolicy`. Each field gets a manual-path test: a run spec that sets it,
run through the CLI. A field that can't map is accepted for one release,
with a deprecation warning in `events.log` and on stderr, and is then removed.
Each diagnostic in `bo_health` that recommended a removed field is updated to
recommend its replacement, or a plain action such as "add initial points by
resuming". The `OptimizerConfig` validation stays SMAUG's own, with the same
error messages.

### Diagnostics

`AxPolicy.diagnostics()` takes the fitted surrogate (lengthscales, noise,
outputscale), the retained acquisition value, and the conditioning and retry
information, and returns them in **today's `bo_diagnostics.json` tick
schema**. `smaug diagnose` and the `smaug-bo-health` skill then work
unchanged.

### Best point

`status.json` keeps reporting the **best observed** point (`best_metric`,
`best_params`). If spike Q2 shows it's cheap, it also adds an optional
`best_predicted` (the model-predicted best) as a new, additive field
(**OQ-06.1**).

### Transition

- **Releases 0.4.x:** `AxPolicy` is the default. The old pipeline stays
  available as a hidden `optimizer.engine: legacy` escape hatch, documented as
  a deprecated migration aid rather than a choice of method. It is removed in
  0.5.
- **Pin policy:** a compatible-release pin on `ax-platform`, and `botorch` as
  Ax requires, recorded in `docs/installation.md`.

## Files to change

- New: `src/smaug/core/ax_policy.py`, `tests/test_ax_policy.py` and
  `benchmarks/` (scripts and their results as CSV).
- Changed: `core/policy.py` (policy selection), the `OptimizerConfig`
  mapping, `pyproject.toml` (`ax-platform` becomes a runtime dependency),
  `docs/surrogate_model.md` and `docs/surrogate_model_diagnostics.md`.
- Removed later: the BO internals of `BoTorchPolicy`, in 0.5.

## Steps

1. Build `AxPolicy`'s experiment from snapshots, with unit tests: from the
   snapshot to the experiment and back, with trial statuses and pending
   points.
2. The fixed generation policy, and the configuration mapping, each with its
   own tests.
3. Extract diagnostics into today's schema. `smaug diagnose` is tested on an
   Ax-backed run.
4. **Parity benchmark** (see Verification).
5. Make `AxPolicy` the default, behind the hidden legacy option.
6. Docs, plus an updated `bo_health` if the diagnostic fields shift.

## Verification

- **Parity benchmark,** saved as CSV in `benchmarks/results/`:
  - Problems: Branin (2D), Hartmann6 (6D), and one small mixed
    integer/categorical problem.
  - 20 seeds each, with the same budget and `init_batch_size`, comparing
    legacy and Ax.
  - Pass if the median simple regret at the budget is no worse than legacy
    beyond a pre-agreed tolerance, and time per candidate is within 2x.
  - Mixed spaces are expected to improve (spike Q9).
- The full suite, the stage 3 harness, and the e2e tests on 2-CPU Linux.
- A 0.3 run directory resumes under 0.4: the experiment is rebuilt from its
  records, and the run continues.

## Risks

- **A behavior shift in results.** Mitigated by the parity benchmark, the
  escape hatch and release notes.
- **Ax API churn.** Mitigated by the pin, by isolating all Ax calls in
  `ax_policy.py`, and by a CI job that tests against the newest Ax version,
  allowed to fail, so breakage shows up early.
- **Rebuild cost on large campaigns** (hundreds of trials). Mitigated by the
  incremental cache, and checked in the benchmark.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-06.1 [OPEN]** Should `best_predicted` (the model-predicted best point) be added to
  `status.json`, or deferred?
  - *Recommendation:* Add it as an additive field, if the spike shows it's cheap.
  - *Decision:* _(unanswered)_
- **OQ-06.2 [OPEN]** How long should the hidden legacy engine stay: one minor release, as
  written, or longer?
  - *Recommendation:* One minor release.
  - *Decision:* _(unanswered)_

## Exit criteria

- The parity benchmark passes.
- `AxPolicy` is the default.
- All diagnostics and skills work.
- 0.3 runs resume.
