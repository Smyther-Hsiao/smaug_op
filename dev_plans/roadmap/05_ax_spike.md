# Stage 5: Ax spike (decision gate G1)

> **Work package C5** (track C, or the project owner; can start now). It is
> investigation only, with no `src/` changes, so it runs alongside everything else. G1
> must be decided before B4 starts. See `00_overview.md`, "Parallel tracks".

## Goal

Find out, with working prototypes rather than documentation, whether Ax can be
SMAUG's optimization engine **while keeping P1 (plain-text files are the
source of truth) and P2 (one fixed BO policy)**. The spike ends with a written
recommendation:
- **Go:** stage 6 as written.
- **Partial:** use Ax for some pieces only.
- **No-go:** keep SMAUG's BoTorch pipeline, and build stages 7 and 8 on
  BoTorch directly.

This stage is time-boxed. Suggested limit: two weeks of focused work.

## Framing: what Ax would add on top of the BoTorch SMAUG already uses

SMAUG already uses BoTorch (`SingleTaskGP`, `qLogNoisyExpectedImprovement`,
`optimize_acqf`, Sobol). BoTorch alone also provides the multi-objective
acquisition SMAUG would use (`qLogNoisyExpectedHypervolumeImprovement`) and
Pareto utilities. So the question is **not** "Ax or nothing". It is what Ax's
layer adds that we would otherwise build and maintain ourselves. The
candidates below are documented Ax features. Whether they work for SMAUG's
case is exactly what the spike tests:
- **Search spaces:** mixed integer and categorical handling, log-scale
  parameters and parameter constraints. Today SMAUG's `_SpaceCodec` rounds
  integers and categorical values after optimizing over a continuous box.
- **Input and outcome transforms and data checks:** normalization,
  standardization and outlier handling, as well-tested defaults.
- **Multi-objective scaffolding:** objective thresholds and inferring a
  reference point, plus Pareto-frontier reporting.
- **Choosing the best point using the model,** not just the best observed
  value.
- **Pending trials** fed into acquisition as `X_pending`, with the trial
  status bookkeeping.
- **Ongoing maintenance:** Ax tracks changes in BoTorch's API, so SMAUG
  wouldn't have to.

What we would give up or have to work around:
- **Dependency weight.** ax-platform 1.3.1 requires `botorch[pymoo]`,
  `jinja2`, `pandas`, `scipy`, `scikit-learn`, `ipywidgets`, `plotly`,
  `pyre-extensions`, `sympy`, `markdown` and `graphviz` **(verified 2026-12-20, PyPI)**.
  That cuts against stage 1's trimming.
- **Version coupling.** Ax pins BoTorch tightly: ax-platform 1.3.1 requires
  `botorch>=0.18.1,<0.18.2` **(verified 2026-12-20)**. SMAUG's `.venv` currently
  has botorch 0.18.1.
- **Ax's own state model:** experiments, trials and generation strategies.
  SMAUG must keep that from becoming the authoritative state.

## Questions the spike must answer

Each question needs a prototype under `spikes/ax/`, which is never shipped,
and a written finding.

| # | Question | Pass criterion |
|---|---|---|
| Q1 | **Plain-text state.** Can an Ax experiment be **rebuilt deterministically from SMAUG's records** (`job_registry.json`, run spec) on every resume, so that no Ax state needs to persist? Ax's JSON export can still be kept as an optional debug snapshot. | Rebuilding, then asking for the next candidate, gives the same candidate (fixed seeds, within tolerance) as an uninterrupted session. No SQL or storage backend needed. |
| Q2 | **Fixed policy.** Can we pin one generation strategy: scrambled, seeded Sobol for `init_batch_size`, then BoTorch with an RBF-ARD `SingleTaskGP` and qLogNEI? This would use Ax's modular BoTorch generator and surrogate specs. The names exist in Ax's `modular_botorch` tutorial on main **(verified 2026-12-20)**: `GenerationStrategy`, `GenerationNode`, `GeneratorSpec(generator_enum=Generators.BOTORCH_MODULAR)`, `SurrogateSpec`/`ModelConfig` (`covar_module_class`, `covar_module_options`), `botorch_acqf_class`, `acquisition_options`, `optimizer_kwargs`, `MinTrials`, and `Client.set_generation_strategy`. | The strategy is built in SMAUG code. No Ax automatic model selection is used. |
| Q3 | **Today's knobs.** Can every `optimizer:` field map onto it? `num_restarts`, `raw_samples`, `batch_limit`, `maxiter`, `mc_samples`, `prune_baseline`, `cache_root`, `noise_floor`, `initial_noise`, `cholesky_jitter`, `cholesky_max_tries`, `lengthscale_prior` (median/confidence or loc/scale) and `sobol.scramble`/`seed`. | Each field either maps, with a test, or gets a documented deprecation. The `gpytorch.settings` knobs can be applied by wrapping candidate generation in a context manager. |
| Q4 | **Async pending points.** With one candidate at a time and `RUNNING` trials marked pending, does Ax pass them as `X_pending`, so it doesn't propose duplicates? | Matches today's pending-aware behavior on the toy problem. No duplicate candidates. |
| Q5 | **Failures and feasibility hook.** Failed trials stay out of the objective model, as today. Can a **SMAUG-owned** feasibility weighting (stage 7: classifiers trained by SMAUG, log-domain weighting with `q=1`) be plugged into Ax's candidate generation, for example as a custom acquisition class or wrapper? | A prototype on a toy problem with a known infeasible region shows fewer proposals there, and the log-domain weighting is checked numerically. |
| Q6 | **Multi-objective.** With two objectives (for example the BraninCurrin test pair), does Ax's multi-objective path work with one fixed method, qLogNEHVI? Is the reference point inferred, or can it be given? | The prototype produces a Pareto front, and the feasibility hook from Q5 still works. |
| Q7 | **Diagnostics.** Can every field `bo_diagnostics.json` records today be extracted from Ax's fitted surrogate? That means lengthscales, noise, outputscale, the acquisition value, condition and retry information, and training-set geometry. | `smaug diagnose` gives equivalent output on an Ax-backed toy run. |
| Q8 | **Space changes on resume.** Can a resume with an added parameter (using `SpaceChangePolicy` defaults) or a removed one rebuild the experiment, with old trials backfilled? | A toy run resumes with an added parameter and keeps improving. |
| Q9 | **Mixed spaces.** With integer and categorical parameters, does Ax handle them better than SMAUG's rounding (no infeasible or duplicate rounded candidates)? | A side-by-side comparison on a small mixed problem. |
| Q10 | **Cost.** Install size, import time, time per candidate compared with today, the supported Python range (with stage 1's 3.11 target), and the license. | Each is documented and acceptable. |

## Deliverable

`dev_plans/roadmap/05_ax_spike_report.md`, containing:
- the Ax, BoTorch and GPyTorch versions tested;
- the answer and evidence for Q1-Q10 (code links, numbers);
- the recommendation (go, partial or no-go), with the specific integration
  shape;
- the pin policy for `ax-platform` and `botorch`;
- updates to stages 6-8 if the findings change them.

## Steps

1. Install Ax in a throwaway venv. Record the versions and the dependency
   tree (for Q10).
2. Q2 and Q1 first. They are the core of P1 and P2, and if either fails, stop
   and write a no-go or partial report.
3. Q4, Q3, Q7: parity with today.
4. Q5 and Q6: the stage 7 and 8 capabilities.
5. Q8, Q9, Q10.
6. Write the report and update stages 6-8.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-05.1 [OPEN]** Is the two-week time box acceptable, and who reviews the spike
  report before gate G1 is decided?
  - *Decision:* _(unanswered)_
- **OQ-05.2 [OPEN]** Is the extra dependency weight that Ax brings (Q10) acceptable in
  principle, if the spike shows it adds real value?
  - *Decision:* _(unanswered)_

## Exit criteria

The report is approved and gate G1 is decided. Nothing from `spikes/` is
merged into `src/`.
