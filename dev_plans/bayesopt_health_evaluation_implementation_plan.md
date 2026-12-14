# Implementation Plan: Bayesian-Optimization Health Evaluation

> **Status: PROPOSED.** This plan is a design record for review. Nothing here is
> implemented yet.

## Purpose

SMAUG now exposes an interpretable set of Bayesian-optimization (BO) hyperparameters
through the run-spec `optimizer:` block (see
[`expose_bayesopt_hyperparameters_implementation_plan.md`](./expose_bayesopt_hyperparameters_implementation_plan.md)
and
[`exploration_exploitation_controls_implementation_plan.md`](./exploration_exploitation_controls_implementation_plan.md)).
Users can now *change* the optimizer's behavior. What they cannot yet do is **tell whether
the optimizer is behaving well**, or **know which knob to turn** when it is not.

This plan adds a **BO health-evaluation** capability with three layers:

1. **Persistence** — the orchestrator iteratively dumps per-tick BO diagnostics to a new
   `bo_diagnostics.json` file, alongside `run_spec.json` / `status.json` /
   `job_registry.json`. This is the single source of truth for health analysis.
2. **Tooling** — a small, dependency-light analysis library + CLI command
   (`smaug diagnose`) that reads `bo_diagnostics.json` (plus the existing state files)
   and computes health signals, each mapped to a concrete `optimizer:` adjustment.
3. **Agent skill** — a `smaug-bo-health` skill that turns those signals into a
   physicist/mathematician-friendly narrative report with actionable, prioritized
   recommendations.

### Design audience

The target reader is a **physicist or mathematician with a strong analytic background but
little or no BO experience.** Consequences for the design:

- Every diagnostic is defined by an **explicit formula** the reader could re-derive, not a
  black-box score.
- Every diagnostic names the **BO mechanism** it probes (posterior variance, lengthscale,
  conditioning, acquisition geometry) with a one-line intuition, cross-referenced to
  `docs/surrogate_model.md`.
- Every health flag ends in a **specific, exposed knob** to change and **which direction**,
  never "tune your priors."

### Non-goals

- **No new optimizer behavior.** This is observe-and-advise only; it never changes proposals.
- **No new BO pipeline variants.** The reduced design space (fixed RBF + qLogNEI) stands.
- **No live control loop / auto-tuning.** Recommendations are surfaced to a human; SMAUG does
  not self-adjust `optimizer:` mid-run.

---

## Background: what is (and isn't) available today

Grounded in the current code (`src/smaug/agents/async_simoptagent.py`,
`src/smaug/orchestrator/optimize_runner.py`):

- **Persisted per run:** `run_spec.json` (incl. the resolved `optimizer` block),
  `status.json` (counts, `best_metric`/`best_params`, resolved `optimizer`),
  `job_registry.json` (per-trial raw `params`, `metric_value`, status, timings),
  `events.log`, `toolpack.resolved.json`.
- **NOT persisted (computed transiently each tick, then dropped):**
  - the fitted GP (`SingleTaskGP`) — `_fit_model` returns it, it is used once, discarded;
  - the **fitted ARD lengthscales** (`model.covar_module.lengthscale`), fitted **noise**
    (`model.likelihood.noise`), **outputscale** (`model.covar_module.outputscale`);
  - the **acquisition value** — `optimize_acqf` returns `(cand, acq_value)` and
    `_propose_one` discards `acq_value` (the `_`);
  - per-trial **normalized coordinates** (`TrialRecord.x_normalized`, memory-only; resume
    re-derives them from raw `params`);
  - any **fit-quality** signal (final MLL, convergence, Cholesky retries used).

The existing `smaug-run-analysis` skill works purely from persisted state and therefore
**explicitly disclaims GP-based confidence** ("the trained GP is not persisted"). This plan
removes that limitation by persisting the GP diagnostics at the moment they exist.

### Key hook points (from research; line numbers approximate)

- `_build_train_data` (`async_simoptagent.py:~2567`) — assembles `(X, y)`, merges duplicates
  (averaging Y), standardizes Y, negates for `min`. The place to capture training-set
  geometry.
- `_fit_model` (`~2634`) — after `model.eval()` (`~2702`), lengthscales/noise/outputscale are
  live. The place to capture fitted GP state.
- `_propose_one` (`~2706`) — `cand, acq_value = optimize_acqf(...)` (`~2782`). Capture
  `acq_value` (currently discarded) and the candidate.
- `_submit_model_batch` (`~2270`) — the tick-level scope where the model, the pending set
  (`X_pending`), and the proposals all coexist. The natural place to assemble a diagnostics
  record and hand it to the writer.
- `_gp_min_samples(dim) = max(3, dim+1)` (`~63`); Sobol→GP switch is
  `completed_count() < init_batch_size`.
- `_SpaceCodec` (`~567`): `encode_one`, `decode_one`, `dim`, `bounds01`.

---

## Layer 1: `bo_diagnostics.json` (persistence)

### File location and lifecycle

- Written to the **run directory**, next to `run_spec.json` / `status.json` /
  `job_registry.json`.
- Written **iteratively**: appended-to after each BO tick that fits a model and proposes
  (i.e. every tick in the BO phase). The Sobol/init phase emits lightweight "no model" ticks
  (see below) so the timeline is complete.
- **Atomic write** using the existing `_write_json` temp-file-then-rename pattern
  (`optimize_runner.py`), to survive crashes/`kill` mid-write.
- **Bounded growth:** the file is a JSON object with a capped list of per-tick records.
  Default cap `max_ticks_retained = 500`; when exceeded, **downsample older records**
  (keep every k-th) rather than dropping the head, so the full-history *trend* is preserved.
  The cap and downsampling factor are configurable (see "Configuration" below). Rationale:
  in the normal regime a record is emitted only when a model is fit and a proposal made
  (gated by job completions of 5 min–2 hr sims), so even multi-day campaigns produce at most
  a few hundred records and the cap rarely binds. It is a **backstop** against pathological
  edge cases (misconfigured near-instant fake-sim runs, or many trivial trials) that would
  otherwise bloat the run dir. No per-tick throttle is needed (see "Resolved decisions").
- **Resume:** on resume, the existing `bo_diagnostics.json` is read and appended to (new ticks
  carry a monotonically increasing `tick_index` and a `resume_generation` counter so analysis
  can see resume boundaries).

### Schema (v1)

```json
{
  "version": 1,
  "run_id": "opt-YYYYMMDD-HHMMSS-NNNN",
  "goal": "max",
  "dim": 2,
  "param_names": ["initial_velocity", "flyer_thickness"],
  "optimizer_resolved": { "...": "the resolved optimizer block, for context" },
  "reference": {
    "expected_uniform_distance": 0.5214,
    "gp_min_samples": 3,
    "botorch_default_lengthscale_median": 5.81
  },
  "ticks": [
    {
      "tick_index": 12,
      "resume_generation": 0,
      "wall_time": "2026-01-02 03:04:05",
      "phase": "bo",
      "n_train": 8,
      "n_pending": 3,

      "gp": {
        "lengthscales": [0.42, 1.97],
        "noise": 1.1e-4,
        "outputscale": 0.83,
        "final_mll": -3.14,
        "cholesky_retries_used": 0,
        "fit_ok": true
      },

      "acquisition": {
        "value": 0.0123,
        "log_value": -4.40,
        "proposed_x01": [0.71, 0.05],
        "proposed_params": {"initial_velocity": 0.099, "flyer_thickness": 0.11}
      },

      "data_geometry": {
        "y_mean_raw": 1234.5,
        "y_std_raw": 88.1,
        "n_duplicates_merged": 1,
        "min_pairwise_dist01": 0.03,
        "mean_pairwise_dist01": 0.48,
        "nn_dist_of_proposal": 0.06
      }
    }
  ]
}
```

Notes:
- **Sobol/init ticks** emit `phase: "sobol"`, `gp: null`, `acquisition: null`, and just the
  `data_geometry` counts available (so the timeline is unbroken).
- All coordinates are in **normalized `[0,1]^d`** space (the space every diagnostic reasons
  in); `proposed_params` is the decoded sim-facing dict for human readability.
- `reference` block is computed **once** at run start and stored so analysis needs no SMAUG
  internals: `expected_uniform_distance` uses the closed-form
  `expected_unit_cube_distance(d)` (see "The expected-distance baseline" below);
  `botorch_default_lengthscale_median = e^{sqrt(2)} * sqrt(d)` (Assumption 3 in
  `docs/surrogate_model.md`).

### Implementation (orchestrator + agent)

1. **Capture in the agent.** Add a small internal method
   `AsyncSimOptAgent._collect_tick_diagnostics(model, train_X, train_y, X_pending, cand,
   acq_value, ...) -> dict` invoked from `_submit_model_batch` once per BO tick. It reads the
   live fitted GP attributes and the (now-retained) acquisition value. **Retain
   `acq_value`** by changing `_propose_one` to return `(x01, acq_value)` (or stash it on a
   small result object) — this is the only behavioral touch, and it is observational.
2. **Numerical safety.** All reads are wrapped defensively (BoTorch/GPyTorch attribute names
   are version-sensitive; see the version note in `docs/surrogate_model.md`). On any failure,
   emit the tick with `gp.fit_ok=false` and a `warning` string rather than crashing the run.
   **The BO loop must never fail because diagnostics failed.**
3. **Write in the runner.** The orchestration runner owns file I/O today
   (`_write_json`, `_append_event`). Add `_append_bo_diagnostics(run_dir, record)` that
   reads-modifies-writes `bo_diagnostics.json` atomically, applying the retention cap. The
   agent exposes the per-tick dict via a callback or a drained queue so the agent stays free
   of file-path concerns (mirrors how status/events are already separated).
4. **Config.** A new optional `diagnostics:` run-spec block (validated like `optimizer:`):
   `enabled: true`, `max_ticks_retained: 500`, `downsample_factor: 2`. Omission →
   diagnostics on with defaults. Persist the resolved block into `run_spec.json` like the
   optimizer block.
5. **Backward/resume compatibility.** Absent file → created on first BO tick. Older runs
   without the file → analysis degrades gracefully to the data-only heuristics of the
   existing `smaug-run-analysis` skill.

---

## Layer 2: the health diagnostics (analysis library + `smaug diagnose`)

A new pure-Python module `src/smaug/reporting/bo_health.py` (peer of `csv_export.py`) that:

- reads `bo_diagnostics.json` + `run_spec.json` + `job_registry.json`;
- computes the signals below (each a documented formula, no SMAUG-internal imports beyond
  reading JSON and a tiny space-normalizer);
- returns a structured `BoHealthReport` object (dataclass) that both the CLI and the skill
  consume;
- has **no heavy dependencies for the read path** (numpy only; torch/botorch NOT required to
  *analyze*, since the GP state is already in the JSON).

A new CLI command `smaug diagnose --run-dir <dir> [--out <path>] [--json]` renders the report
as text (default), or dumps the structured `BoHealthReport` as JSON (`--json`) for
programmatic/skill use. It follows the existing `cmd_export_csv` pattern in `cli.py`.

### The diagnostics

Each diagnostic below lists: **what it measures**, the **formula**, the **BO intuition**
(for the analytic-but-BO-naive reader), and the **actionable knob**.

#### A. The expected-distance baseline (lengthscale sanity)

The `dev_plans/expected_distance.py` script computes, in closed form, the expected Euclidean distance
between two i.i.d. uniform points in `[0,1]^d`:

$$ \bar r_d = \mathbb{E}\,\lVert X - Y\rVert_2, \quad X,Y \sim \mathrm{Unif}([0,1]^d). $$

This is the **natural yardstick for lengthscales**, because a fitted lengthscale $\ell_i$ is a
distance *in the same normalized units*. Fold `expected_unit_cube_distance` into
`bo_health.py` (moving/adopting the user's script) and store $\bar r_d$ in the diagnostics
`reference` block.

- **What it measures.** Whether the fitted ARD lengthscales are on a sensible scale relative
  to how far apart random points actually are in this dimension.
- **Formula.** Per dimension, the ratio $\rho_i = \ell_i / \bar r_d$ (and the aggregate
  $\bar\ell / \bar r_d$). Also compare to the BoTorch prior median
  $m_d = e^{\sqrt 2}\sqrt d$ via $\ell_i / m_d$.
- **Intuition.** $\ell_i \gg \bar r_d$: the model thinks the objective barely varies across
  the whole domain → **oversmoothing**, exploitation-heavy, and near-collinear kernel rows
  (conditioning risk). $\ell_i \ll \bar r_d$: the model de-correlates faster than points are
  spaced → the GP reverts to prior between points, $s(x)$ spikes → **over-exploration**, and
  a multimodal acquisition surface. (See `docs/surrogate_model.md`, "How lengthscale
  mechanistically shapes exploration vs. exploitation.")
- **Actionable knob.** `optimizer.model.lengthscale_prior.median` (shorten to fight
  oversmoothing / lengthen to fight over-exploration), tightened with `confidence`. Report
  the *current effective* prior median (from the resolved config) alongside the fitted values
  so the recommendation is concrete: "fitted $\bar\ell = 3.1$ vs. baseline $\bar r_2 = 0.52$;
  set `median: 0.4, confidence: 2.0`."

#### B. ARD anisotropy (which parameters the optimizer is actually searching)

- **What it measures.** How unevenly the model weights the parameters.
- **Formula.** From the fitted lengthscale vector: report per-dimension $\ell_i$, the ratio
  $\max_i \ell_i / \min_i \ell_i$, and flag any dimension with
  $\ell_i > c \cdot \bar r_d$ (default $c=3$) as **effectively inactive** (the acquisition is
  nearly flat along it — see the ARD paragraph in `docs/surrogate_model.md`).
- **Intuition.** A parameter with a huge fitted lengthscale is one the GP has decided doesn't
  matter; qLogNEI then stops varying it. This is either a true insight (drop/fix the param) or
  a symptom of too little signal in that dimension.
- **Actionable knob.** Structural, not a single scalar: the recommendation is to consider
  **fixing that parameter** (`low == high`) on `resume`, or **widening** its bound if the flat
  response is because the explored sub-range is too narrow. Tie to a `resume` with a space
  change (an operation the user has).

#### C. Posterior-uncertainty collapse vs. healthy convergence

- **What it measures.** Whether the run is converging because it *found* an optimum or because
  the model became *overconfident* (uncertainty collapsed prematurely).
- **Formula (data-driven, no live GP needed at analysis time).** Track the acquisition
  `value` trajectory over ticks (already persisted). A healthy converging run shows a
  **declining acquisition value** as improvement opportunities shrink. Combine with the
  best-so-far metric trace (from `job_registry.json`): (i) acquisition ↓ **and** metric still
  improving = healthy exploitation; (ii) acquisition ↓ **and** metric flat for the last $N$
  ticks = converged (report confidence high if also interior + well-sampled); (iii)
  acquisition ↓ early **while** space coverage is poor = **premature collapse**.
- **Coverage measure.** From training coordinates: fraction of the domain within the
  neighbor radius (default `0.1` normalized L2) of some sample, or a coarse cell-occupancy
  count on a $[0,1]^d$ grid. Compare mean pairwise distance to $\bar r_d$ (diagnostic A's
  baseline): mean pairwise distance $\ll \bar r_d$ ⇒ clustered ⇒ low coverage.
- **Intuition.** qLogNEI's exploration term scales with the posterior std $s(x)$. If $s(x)$
  is small everywhere too early (large lengthscales + clustered data), the acquisition goes
  quiet before the space is covered.
- **Actionable knob.** Premature collapse → **shorten `lengthscale_prior.median`** (more
  exploration) and/or **raise `init_batch_size`**/`total_evals` (more coverage), and/or
  **raise `sobol` coverage** by starting a fresh, better-seeded design. Healthy convergence →
  no change; report "confident."

#### D. Conditioning / numerical-stability health

- **What it measures.** Whether GP fits are numerically stressed (the "not p.d." regime).
- **Formula.** From persisted `gp.cholesky_retries_used`, `gp.fit_ok`, and `gp.noise`
  compared to the configured `noise_floor`: flag ticks where retries > 0, where `fit_ok` is
  false, or where fitted noise is pinned at the floor. Cross with diagnostic A (large
  lengthscales) and the min-pairwise-distance geometry (clustered points).
- **Intuition.** Clustered points + large lengthscales make kernel rows nearly identical →
  ill-conditioned Cholesky. This is a **numerical**, not modeling, problem. (See the
  noise-floor-vs-jitter box in `docs/surrogate_model.md`.)
- **Actionable knob.** **Raise `optimizer.model.cholesky_jitter` first** (and/or
  `cholesky_max_tries`); only touch `noise_floor` if the objective is genuinely noisy.
  Explicitly warn against the common mistake of raising `noise_floor` to fix conditioning.

#### E. Noise-floor appropriateness (precision near the optimum)

- **What it measures.** Whether the smoothing noise floor is blunting resolution between
  near-tied top candidates.
- **Formula.** Standardized-metric scale: since Y is standardized, `noise_floor` is in units
  of the metric's std. Compute the **standardized metric gap** between the best and the
  runner-up cluster; if that gap is comparable to or below `sqrt(noise_floor)`, the floor may
  be smoothing away real differences. Use `y_std_raw` (persisted) to translate back to
  physical units for the report.
- **Intuition.** A non-zero noise floor makes the GP a smoother; near the optimum it shrinks
  the posterior mean toward neighbors, so two genuinely-different good points look the same.
- **Actionable knob.** For near-deterministic simulations resolving fine differences,
  **lower `optimizer.model.noise_floor`**. (Do **not** switch acquisition — the reduced
  design space stands.)

#### F. Failure-region feedback (does the optimizer keep proposing into failures?)

- **What it measures.** Whether proposals repeatedly land near known failed regions — a known
  limitation today (the objective GP excludes failures; there's no feasibility model yet).
- **Formula.** For each BO-phase proposal, the normalized distance to the nearest **failed**
  trial vs. nearest **successful** trial (both from `job_registry.json`). Flag if a
  meaningful fraction of recent proposals are nearest to failures.
- **Intuition.** Without a feasibility model, the acquisition can be drawn into regions the
  workflow can't complete. This diagnostic quantifies the pain and motivates the (separate)
  binary-constraints feature.
- **Actionable knob.** Short-term: **narrow the offending bound** on `resume` to exclude the
  failing region; forward pointer to
  [`unknown_binary_constraints_implementation_brief.md`](./unknown_binary_constraints_implementation_brief.md)
  as the principled fix.

#### G. Acquisition-optimizer effort adequacy

- **What it measures.** Whether `optimize_acqf` is finding good maxima on a spiky surface.
- **Formula (soft).** Correlate short fitted lengthscales (diagnostic A: spiky ⇒ multimodal
  acquisition) with low/erratic acquisition values and near-duplicate proposals
  (`nn_dist_of_proposal` small repeatedly). This is a heuristic that the solver may be
  under-resourced for the surface it faces.
- **Intuition.** Short lengthscales make the acquisition surface bumpy; too few restarts can
  settle on poor local maxima. (See the dependency-chain diagram in
  `docs/surrogate_model.md`.)
- **Actionable knob.** **Raise `optimizer.acquisition.num_restarts` and `raw_samples`.** Note
  this is lower-leverage than fixing the lengthscale itself; recommend it as secondary.

### Report data model

`BoHealthReport` (dataclass, JSON-serializable) with: run identity; per-diagnostic result
(`id`, `severity` ∈ {ok, info, warn, critical}, `evidence` numbers, `intuition` string,
`recommendation` {knob, direction, suggested value, operation}); and an overall
`headline` + prioritized `recommendations` list. This structure is what the skill renders.

---

## Layer 3: the `smaug-bo-health` agent skill

A new skill (peer of `smaug-run-analysis`), living at
`.opencode/skills/smaug-bo-health/SKILL.md` with a `reference/` folder. It:

- **Prefers `bo_diagnostics.json`.** If present, uses the GP-aware diagnostics above and can
  legitimately speak about lengthscales, posterior behavior, and conditioning. If absent
  (legacy/aborted-early runs), it **degrades to `smaug-run-analysis`'s data-only heuristics**
  and says so explicitly.
- **Invokes the library, doesn't re-derive.** The skill runs `smaug diagnose --json` (or
  reads `bo_diagnostics.json` and applies the documented formulas) rather than reimplementing
  the math in prose. `reference/bo-health-schema.md` documents the `bo_diagnostics.json`
  schema and every formula/threshold, exactly as `smaug-run-analysis` has its
  `analysis-schema.md`.
- **Writes for the analytic-but-BO-naive reader.** Each finding: (1) the mechanism in one
  sentence tied to `docs/surrogate_model.md`; (2) the numeric evidence; (3) the exact
  `optimizer:` change and direction. No unexplained BO jargon.
- **Output contract** mirrors `smaug-run-analysis`: a tight in-chat digest (headline
  severity, the single most important knob to turn, path to the report) + a full Markdown
  report written **outside** the run directory (`./smaug_reports/bo_health_<run_id>_<ts>.md`).
- **Read-only w.r.t. the run directory.** Never mutates run state.
- **Ties recommendations to real operations.** Every recommendation resolves to a concrete
  `resume`/`resume-backend` with an `optimizer:` override (the deep-merge already supported)
  or a space change — leveraging the existing `smaug-resume-run` skill. Where useful, emit the
  minimal override run-spec snippet.

### Relationship to existing skills

- `smaug-run-analysis` stays the **general** run reviewer (progress, failures,
  boundary-sticking, throughput). It gains a one-line pointer: "for BO-internal health
  (lengthscales, exploration balance, conditioning), see `smaug-bo-health`."
- `smaug-bo-health` is the **BO-internals specialist**, and hands off to `smaug-resume-run`
  to enact any recommended `optimizer:` change.

---

## Files Touched (planned)

| File | Change |
|------|--------|
| `src/smaug/agents/async_simoptagent.py` | `_propose_one` returns `acq_value` (retain, don't discard); `_collect_tick_diagnostics(...)`; emit per-tick record from `_submit_model_batch` via callback/queue; defensive attribute reads. Add `DiagnosticsConfig` dataclass + wire into `OptimizationRun`/`start_run`/resume, mirroring `OptimizerConfig`. |
| `src/smaug/orchestrator/optimize_runner.py` | `_append_bo_diagnostics(run_dir, record)` (atomic RMW with retention cap); parse/validate/persist the `diagnostics:` block; write `reference` block at run start; thread through resume. |
| `src/smaug/reporting/bo_health.py` (new) | `expected_unit_cube_distance` (adopt `dev_plans/expected_distance.py`); `load_bo_diagnostics`; diagnostics A–G; `BoHealthReport`. numpy-only read path. |
| `src/smaug/reporting/__init__.py` | Export the new entry points. |
| `src/smaug/cli.py` | `cmd_diagnose` + `diagnose` subparser (`--run-dir`, `--out`, `--json`), following `cmd_export_csv`. |
| `.opencode/skills/smaug-bo-health/SKILL.md` (new) + `reference/bo-health-schema.md` (new) | The skill + its field/formula reference. |
| `.claude/skills/smaug-run-analysis/SKILL.md` | Cross-reference to `smaug-bo-health`. |
| `docs/surrogate_model.md` | New "Evaluating BO health" section linking each diagnostic to the mechanisms already documented; add `bo_diagnostics.json` to the persisted-files list. |
| `docs/cli.md`, `AGENTS.md` | Document `smaug diagnose`, `bo_diagnostics.json`, and the `diagnostics:` run-spec block. |
| `tests/test_bo_health.py` (new), `tests/test_bo_diagnostics_persistence.py` (new) | Unit tests (below). Fold the `dev_plans/expected_distance.py` script into the library + its test. |

---

## Testing Plan

**Persistence (`test_bo_diagnostics_persistence.py`):**
1. A short BO run writes `bo_diagnostics.json` with monotonic `tick_index`, a `reference`
   block, and one record per BO tick; Sobol ticks carry `gp: null`.
2. Captured lengthscales/noise/outputscale match the live model within tolerance (patch
   `_fit_model` to inject a known model).
3. `acq_value` is retained and equals `optimize_acqf`'s second return (patch `optimize_acqf`).
4. Retention cap downsamples older records but preserves first/last and monotonic indices.
5. Diagnostics failure (patched to raise) sets `fit_ok=false` + `warning` and **does not**
   fail the run.
6. Resume appends with an incremented `resume_generation` and continued `tick_index`.
7. Atomic write survives an interrupted write (temp file, rename).

**Analysis (`test_bo_health.py`):**
1. `expected_unit_cube_distance(d)` matches known values (e.g. $d=1 \Rightarrow 1/3$; spot-check
   $d=2,3$ against a Monte-Carlo estimate within tolerance) — pins the ported script.
2. Each diagnostic A–G on synthetic `bo_diagnostics.json`: oversmoothing (large $\ell$) →
   diagnostic A `warn` + `median`-shorten recommendation; conditioning (retries>0) →
   diagnostic D → `cholesky_jitter`; premature collapse (acq↓ + poor coverage) → C; etc.
3. Missing `bo_diagnostics.json` → report degrades gracefully with the documented caveat.
4. `BoHealthReport` JSON round-trips; `smaug diagnose --json` output validates against the
   schema.
5. Recommendations reference only **exposed** knobs and real operations (assert the knob
   names are members of the `optimizer:` schema).

---

## Rollout / sequencing

1. **Persistence first** (Layer 1) — value even before analysis: users can inspect
   `bo_diagnostics.json` directly. Ship with `diagnostics.enabled` defaulting on.
2. **Library + CLI** (Layer 2) — `smaug diagnose` consuming the file.
3. **Skill** (Layer 3) — narrative layer on top of the CLI/library.

Each layer is independently shippable and testable. Backward compatibility is preserved
throughout: absent `bo_diagnostics.json` degrades to today's data-only analysis, and the
`diagnostics:` block (like `optimizer:`) is fully optional.

---

## Resolved decisions

These were open questions during drafting; they are now settled and reflected in the plan
above.

1. **Retention policy → cap + downsample in the writer.** `_append_bo_diagnostics` enforces
   `max_ticks_retained` (default 500) and downsamples older records (keep every k-th,
   `downsample_factor` default 2), preserving first/last and the full-history *trend*. This
   bounds run-dir size at the source rather than deferring it to analysis. In the normal
   regime (records gated by 5 min–2 hr job completions) the cap rarely binds; it is a
   backstop against pathological fast-tick edge cases.
2. **Legacy re-fit → no.** `smaug diagnose` / `bo_health.py` keep a **numpy-only** read path
   and never import torch/botorch at analysis time. Runs that predate `bo_diagnostics.json`
   degrade to the data-only heuristics of `smaug-run-analysis` (with an explicit caveat); the
   recommendation for GP-aware health on such runs is to start/resume a run that emits
   diagnostics, not to reconstruct a version-sensitive GP offline.
3. **Skill structure → dedicated `smaug-bo-health` peer skill.** Kept separate from
   `smaug-run-analysis` (which stays the general run reviewer), with bidirectional
   cross-links. The audience (BO-internals) and evidence base (`bo_diagnostics.json` GP state)
   differ enough to warrant a specialist skill that hands off to `smaug-resume-run` to enact
   changes.
4. **Tick throttle → not needed; omitted.** SMAUG targets long-running simulations
   (5 min–2 hr each on an HPC backend). A BO diagnostic record is emitted only when the
   orchestrator actually **fits a model and proposes**, which is gated by job *completions*,
   not the poll `tick_seconds` (10–15 s). The realistic record cadence is therefore
   minutes-to-hours, and even multi-day campaigns produce at most a few hundred records. A
   `min_seconds_between_records` throttle would add config surface for a problem that does not
   arise in the target regime; the `max_ticks_retained` cap (decision 1) is a sufficient
   backstop for degenerate cases. **No throttle field is added to the `diagnostics:` block.**
