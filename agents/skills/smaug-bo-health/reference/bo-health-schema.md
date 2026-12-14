# SMAUG BO Health — Schema & Formula Reference

Canonical field-level reference for the `smaug-bo-health` skill. The `SKILL.md`
workflow points here for the exact `bo_diagnostics.json` schema and every
diagnostic formula/threshold. Do not re-derive these from SMAUG source.

The analysis is implemented in `smaug.reporting.bo_health` and surfaced as
`smaug diagnose --run-dir <dir> [--json] [--out <path>]`. Prefer running the CLI
and interpreting its structured output over reimplementing the math.

## `bo_diagnostics.json`

Written iteratively by the orchestrator to the run directory (peer of
`run_spec.json` / `status.json` / `job_registry.json`), appended-to after each
BO tick, capped and downsampled to bound growth. Atomic write (temp + rename).

Top-level envelope:

| Field | Type | Meaning |
|-------|------|---------|
| `version` | int | Schema version (currently 1) |
| `run_id` | string | `opt-YYYYMMDD-HHMMSS-NNNN` |
| `goal` | string | `max` or `min` |
| `dim` | int | Problem dimension |
| `param_names` | list[str] | Parameter names in normalized-space order |
| `optimizer_resolved` | object | Resolved `optimizer:` block (context) |
| `reference` | object | One-time yardsticks (see below) |
| `ticks` | list[object] | Per-tick records (see below) |

`reference` block (computed once at run start):

| Field | Type | Meaning |
|-------|------|---------|
| `expected_uniform_distance` | float \| null | `r_d = E‖X−Y‖` for `X,Y~Unif([0,1]^d)` |
| `gp_min_samples` | int | `max(3, dim+1)`: Sobol→GP switch threshold |
| `botorch_default_lengthscale_median` | float | `e^{√2}·√d` (BoTorch default prior median) |

Per-tick record (`ticks[]` element):

| Field | Type | Meaning |
|-------|------|---------|
| `tick_index` | int | Monotonic across the whole run (continues on resume) |
| `resume_generation` | int | Bumped each resume (marks resume boundaries) |
| `wall_time` | string | `YYYY-MM-DD HH:MM:SS` |
| `phase` | string | `bo` or `sobol` |
| `n_train` | int | Training points the model was fit against |
| `n_pending` | int | Pending (in-flight) points at fit time |
| `gp` | object \| null | GP state (null in Sobol phase) |
| `acquisition` | object \| null | Acquisition state (null in Sobol phase) |
| `data_geometry` | object \| null | Training-set geometry + y-scale |

`gp` sub-object (BO phase):

| Field | Type | Meaning |
|-------|------|---------|
| `lengthscales` | list[float] | Fitted ARD lengthscales (normalized units) |
| `noise` | float | Fitted observation noise (standardized-Y units) |
| `outputscale` | float | Fitted kernel outputscale |
| `fit_ok` | bool | False if a defensive read failed |
| `warning` | string | Present when `fit_ok` is false |
| `cholesky_retries_used` | int | (may be absent) Cholesky retries this fit |
| `final_mll` | float | (may be absent) Final marginal log-likelihood |

`acquisition` sub-object (BO phase):

| Field | Type | Meaning |
|-------|------|---------|
| `log_value` | float | Raw qLogNEI value (log scale) — what `optimize_acqf` returns |
| `value` | float \| null | `exp(log_value)` (best-effort) |
| `proposed_x01` | list[float] | First proposal of the batch, normalized `[0,1]^d` |
| `proposed_params` | object | Decoded sim-facing params for readability |

`data_geometry` sub-object:

| Field | Type | Meaning |
|-------|------|---------|
| `min_pairwise_dist01` | float | Min pairwise L2 among training points |
| `mean_pairwise_dist01` | float | Mean pairwise L2 among training points |
| `nn_dist_of_proposal` | float | Nearest-neighbor distance of the proposal to training |
| `y_mean_raw` | float | Mean of raw (non-standardized) completed metrics |
| `y_std_raw` | float | Std of raw completed metrics |

All coordinates are in **normalized `[0,1]^d`** space. Missing
`bo_diagnostics.json` ⇒ degrade to the data-only heuristics of
`smaug-run-analysis`.

## The expected-distance baseline `r_d`

`r_d = E‖X − Y‖_2` for two i.i.d. uniform points in `[0,1]^d` (closed form via
`expected_unit_cube_distance(d)`). It is the natural yardstick for lengthscales
because a fitted lengthscale is a distance in the *same* normalized units.
Known: `r_1 = 1/3`; `r_2 ≈ 0.5214`; `r_3 ≈ 0.6617`.

## Diagnostics A-G

Each returns `severity ∈ {ok, info, warn, critical}`, numeric `evidence`, an
`intuition` string, and (when actionable) a `recommendation` mapped to an
exposed knob. Recommendations use only the `optimizer:` schema knobs (or a
structural `space` change on resume).

### A. Lengthscale scale vs. expected-distance baseline
- **Measures:** fitted ARD lengthscale magnitude relative to `r_d`.
- **Formula:** per-dim ratio `ρ_i = ℓ_i / r_d`; aggregate `mean(ℓ)/r_d`; also
  compare to `botorch_default_lengthscale_median`.
- **Thresholds:** `mean(ℓ)/r_d > 3` ⇒ **oversmoothing** (warn); `< 0.33` ⇒
  **over-exploration** (warn).
- **Knob:** `optimizer.model.lengthscale_prior.median` — **decrease** to fight
  oversmoothing, **increase** to fight over-exploration; tighten with
  `confidence`.

### B. ARD anisotropy
- **Measures:** how unevenly the model weights parameters.
- **Formula:** per-dim `ℓ_i`; `max ℓ / min ℓ`; flag dim as *effectively inactive*
  if `ℓ_i > 3·r_d`.
- **Knob:** structural — consider fixing an inactive param (`low == high`) on
  `resume`, or **widening** its bound if the explored sub-range was too narrow.

### C. Posterior-uncertainty collapse vs. healthy convergence
- **Measures:** whether convergence is because it *found* an optimum or the model
  became *overconfident* prematurely.
- **Formula:** acquisition `log_value` trajectory (declining?) combined with the
  goal-aware best-so-far metric trace (from `job_registry.json`) and coverage
  (`mean_pairwise_dist01` vs. `r_d`). Premature collapse = acquisition ↓ **and**
  coverage poor (`mean_pd < 0.5·r_d`) **and** metric not improving. Healthy =
  acquisition ↓ **and** metric improving.
- **Knob:** premature collapse ⇒ **shorten** `lengthscale_prior.median` and/or
  raise `init_batch_size` / `total_evals` for coverage.

### D. Conditioning / numerical stability
- **Measures:** whether GP fits are numerically stressed ("not p.d.").
- **Formula:** count ticks with `cholesky_retries_used > 0`, `fit_ok == false`,
  or `noise` pinned at the configured `noise_floor`.
- **Severity:** any retries ⇒ warn; any fit failure ⇒ critical.
- **Knob:** **raise `optimizer.model.cholesky_jitter` FIRST** (and/or
  `cholesky_max_tries`). Do **not** raise `noise_floor` to fix conditioning —
  that changes the model, not just the numerics.

### E. Noise-floor appropriateness
- **Measures:** whether the smoothing noise floor blunts resolution between
  near-tied top candidates.
- **Formula:** standardized best-vs-runner-up gap
  `(best − runnerup) / y_std_raw`; flag if `≤ sqrt(noise_floor)`.
- **Knob:** for near-deterministic sims, **lower** `optimizer.model.noise_floor`.
  (Do not switch acquisition.)

### F. Failure-region feedback
- **Measures:** whether proposals repeatedly land nearer known **failed** trials
  than **successful** ones (no feasibility model exists yet).
- **Formula:** for recent BO proposals, compare normalized distance to nearest
  failed vs. nearest successful trial (from `job_registry.json`); flag if
  `≥ 40%` of recent proposals are nearest to a failure.
- **Knob:** short-term, **narrow** the offending `space` bound on `resume`.
  Principled fix: `unknown_binary_constraints_implementation_brief.md`.

### G. Acquisition-optimizer effort adequacy (soft)
- **Measures:** whether `optimize_acqf` is under-resourced on a spiky surface.
- **Formula (heuristic):** short lengthscales (`mean(ℓ) < 0.33·r_d`) correlated
  with repeated near-duplicate proposals (`nn_dist_of_proposal < 0.02`).
- **Knob:** **raise** `optimizer.acquisition.num_restarts` and `raw_samples`.
  Secondary to fixing the lengthscale prior (A).

## Severity → recommendation priority

Recommendations are ordered by severity (critical > warn > info) then diagnostic
id (A..G). The headline surfaces the worst severity and the single
highest-priority knob.

## `optimizer:` knobs referenced (all exposed)

- `optimizer.model.lengthscale_prior.median` (+ `confidence`) — A, C
- `optimizer.model.cholesky_jitter`, `optimizer.model.cholesky_max_tries` — D
- `optimizer.model.noise_floor` — E
- `optimizer.acquisition.num_restarts`, `optimizer.acquisition.raw_samples` — G
- `space` (structural change on resume) — B, F
- run-level: `init_batch_size`, `total_evals` — C

## `diagnostics:` run-spec block (persistence config)

Optional, validated like `optimizer:`; omission ⇒ defaults.

| Field | Default | Meaning |
|-------|---------|---------|
| `enabled` | `true` | Capture + persist per-tick diagnostics |
| `max_ticks_retained` | `500` | Cap on retained tick records (backstop) |
| `downsample_factor` | `2` (≥2) | Downsample older records when the cap binds |
