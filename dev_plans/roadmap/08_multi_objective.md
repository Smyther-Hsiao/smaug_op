# Stage 8: multi-objective optimization with one fixed method

## Goal

Let a campaign optimize **several objectives at once** and report a Pareto
front. SMAUG chooses one method; users don't pick scalarizations or
acquisition variants.

## How it's split across work packages (track B)

- **B3, stage 8a: problem definition and files.** Independent of the engine;
  can start once B1's contract K2 is merged. It covers the run-spec schema,
  validation and resume rules; the postprocess contract; the registry, status
  and CSV changes, with readers for both old and new versions; the
  `smaug-optimization-setup` skill questions; and the K4 and K5 updates. No
  candidate generation.
- **B6, stage 8b: the method.** After B4 (or on `BoTorchPolicy` if G1 is
  no-go): the model list, qLogNEHVI, the reference point, composition with
  feasibility, diagnostics, and the benchmark.

## How users experience it (the user-experience goal)

The `smaug-optimization-setup` skill asks in plain language: "Are you
optimizing one quantity or trading several off? For each one, is smaller or
larger better? Is there a value beyond which you don't care?" It writes the
`objectives:` block from the answers. Users are never asked about reference
points, hypervolume or acquisition functions. Results are presented by
`smaug-run-analysis` as "the best trade-offs found", with a table and the
CSV.

## Problem definition (what users configure)

The run spec gains an `objectives:` list. A single `goal:` keeps working
exactly as today.

```yaml
objectives:
  - name: drag
    goal: min
  - name: lift
    goal: max
    threshold: 1.2      # optional: the worst value still worth having
```

- **Postprocess contract.** A tool for a multi-objective campaign returns
  `{"metrics": {"drag": 0.31, "lift": 1.4}}`. The single-objective
  `{"metric": x}` contract is unchanged.
- **Validation:**
  - the names are unique;
  - the count is between 2 and 4 (hypervolume cost grows quickly; documented);
  - every name is present in every result.
- **Failures.** If *any* objective is missing or non-finite, the result is
  `METRIC_FAIL`. This is all-or-nothing in this version (**OQ-08.1**).
  The feasibility learning from stage 7 picks these up as metric-stage
  failures.
- **On resume,** the set of objectives cannot change (just as
  `setup_tool_name` cannot today). Thresholds may change.

## The fixed method (P2)

| Part | Method |
|---|---|
| Surrogate | One independent `SingleTaskGP` per objective (a model list), each with the same RBF-ARD kernel, lengthscale prior, and noise and jitter settings as the single-objective policy |
| Acquisition | **qLogNEHVI** (`qLogNoisyExpectedHypervolumeImprovement`), `q=1`, with pending points from running trials. The stage 7 feasibility weighting is applied in the log domain, as for qLogNEI. |
| Reference point | The user's `threshold`s where given. Otherwise inferred from the observed data: Ax's inference if G1 is go (shown by spike Q6), else BoTorch's `infer_reference_point` **(verified 2026-12-20: present in `botorch.utils.multi_objective.hypervolume` in 0.18.1)**. Every inferred value is recorded in `bo_diagnostics.json` so the method stays transparent. |
| Initial design | The same seeded Sobol phase as for single objectives |

Not offered: ParEGO, random scalarizations, choosing between EHVI and NEHVI,
or setting objective weights. The `optimizer:` knobs (restarts, samples,
`mc_samples` and so on) apply unchanged.

## Results and files

- **`status.json`:**
  - for multi-objective runs, `pareto_front`, a list of
    `{params, metrics, trial_id}`;
  - `hypervolume`, measured against the recorded reference point;
  - `n_pareto`.

  `best_metric` and `best_params` are omitted for multi-objective runs. The
  file schema gets a version bump, and the analysis skills are updated.
- **`job_registry.json`:** a `metric_values` map alongside the existing
  `metric_value`.
- **`smaug export-csv`:** one column per objective, plus an `on_pareto_front`
  flag.
- **`bo_diagnostics.json`:** the per-tick `gp` block becomes per-objective,
  `{name: {...}}`, plus the reference point and the hypervolume. The schema
  version goes up, and the readers accept both shapes.

## Diagnostics (`bo_health`)

- Diagnostics A-G run **per objective model**, reported once per objective.
- A new diagnostic **I, hypervolume stagnation**: no hypervolume gain over
  recent ticks, with recommendations such as "check thresholds" or "add
  initial points".
- `smaug diagnose` shows the Pareto front size and the hypervolume trend.

## Steps

**B3 (8a):**
1. The run-spec schema, validation and resume rules, with tests.
2. The postprocess contract and the registry, status and CSV changes, with
   readers for the old and new versions (P4). Update `docs/file_formats.md`
   (K4) and the settings list (K5).
3. The skill questions in `smaug-optimization-setup`, and Pareto reporting in
   `smaug-run-analysis`, working from the files alone.

**B6 (8b):**
4. The policy (in `AxPolicy`, or `BoTorchPolicy` if G1 is no-go): the model
   list, qLogNEHVI, the reference point, and composition with feasibility.
5. Diagnostics: per-objective A-G, plus diagnostic I in `bo_health` and in
   `smaug-bo-health`.
6. The benchmark: BraninCurrin (2 objectives) and DTLZ2 with 3 objectives
   (both in `botorch.test_functions.multi_objective`, verified 2026-12-20 on
   0.18.1), 20 seeds. Track hypervolume against Sobol-only, and against a
   scalarized baseline that's run only in the benchmark.
7. Docs: `docs/multi_objective.md`, and the end-to-end example
   `examples/toy_moo_cli/`.

## Verification

- Hypervolume on the benchmark is clearly above the Sobol-only baseline at the
  budget.
- A two-objective toy campaign end to end, including a walltime stop and a
  resume.
- Single-objective campaigns are unchanged (the e2e tests and the parity
  benchmark from stage 6).

## Risks

- **Acquisition cost grows with the number of objectives and the size of the
  Pareto front.** The 4-objective cap, and the benchmark records time per
  candidate.
- **Inferred reference points can be poor early in a run.** They are recorded,
  `bo_health` diagnostic I flags stagnation, and users can set thresholds.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-08.1 [OPEN]** **Partial metrics:** if one objective fails but the others are fine,
  should the result be all-or-nothing `METRIC_FAIL`, or should each objective be stored
  separately?
  - *Recommendation:* All-or-nothing for this version.
  - *Decision:* _(unanswered)_
- **OQ-08.2 [OPEN]** **Constraints on observed metrics** (for example "stress < X", a
  measured value rather than a binary failure). Should they be planned as a later stage
  (Ax outcome constraints, or constrained qLogNEI/NEHVI)?
  - *Recommendation:* Yes, as a stage 10 after multi-objective.
  - *Decision:* _(unanswered)_
- **OQ-08.3 [OPEN]** **More than 4 objectives:** keep the cap, or support it with a
  cheaper hypervolume approximation?
  - *Recommendation:* Keep the cap until someone needs more.
  - *Decision:* _(unanswered)_

## Exit criteria

- The multi-objective benchmark passes.
- A two-objective e2e run works, including walltime resume.
- Single-objective behavior is unchanged.
- Skills and docs are updated.
