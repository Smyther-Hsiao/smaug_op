# SMAUG roadmap: overview

## Purpose

This folder holds the staged plan for the next generation of SMAUG. The aim is
to build on established tools (Ax, BoTorch, Flux) instead of maintaining our own
versions of what they already do well, while making SMAUG's specific niche
sharper and easier to explain.

Each stage has its own document. Each one can be planned, approved, built and
released separately. This overview gives the principles all stages share, the
order of the stages, and the decision points between them.

## What SMAUG is (the niche to cement)

SMAUG is the **HPC-native, file-based, opinionated front end for Bayesian
optimization of expensive simulations**. Its specific value:

1. **The orchestrator is itself a batch job.** It survives walltime
   (signal-driven clean shutdown, then `resume-backend`, which resubmits the
   trials the walltime cancelled). It does not depend on a long-lived process
   on a login node.
2. **Everything is plain, readable files.** Run state lives in JSON, YAML, CSV
   and plain-text logs inside the run directory. There is no database, no
   server and no binary state.
3. **One opinionated BO strategy.** Users choose the problem: parameters,
   objectives and budget. SMAUG chooses the method. There is no menu of
   acquisition functions, kernels or models.
4. **A simulation-shaped tool contract:** setup, submit, status, postprocess
   and cancel tools around a user's existing code. These tools can run in a
   separate Python environment through the bridge.
5. **Diagnostics a scientist can act on.** BO health checks map each finding to
   a specific setting to change.
6. **AI-assisted workflows.** Agent skills cover setup, submission, analysis and
   resume.

## Principles (non-negotiable across all stages)

- **P1. Plain-text state only.** Every persisted artifact is human-readable
  ASCII: JSON, YAML, CSV or a log file. SMAUG's own files are the **source of
  truth**. Any third-party engine state (for example an Ax experiment) is
  *derived* from them and can be rebuilt; it is never the only copy.
- **P2. One BO policy, not a menu.** SMAUG ships one fixed method for each
  problem class. It chooses the method automatically from the problem's shape,
  for example multi-objective or not. Only the numerical settings that exist
  today stay exposed (the `optimizer:` block), plus whatever new problem
  definitions need, such as objective directions or reference points.
- **P3. Build on giants, inside SMAUG's boundary.** We use Ax and BoTorch for
  modeling and candidate generation, and Flux and SLURM for scheduling. SMAUG
  keeps ownership of the run lifecycle, the files, the tool contract and the
  walltime/resume behavior.
- **P4. Existing users keep working.** The CLI commands, the run directory
  layout and the toolpack and run-spec formats stay backward compatible, or
  get a documented migration. A run directory written by a released version
  can still be resumed (or a clear migration error explains why not).
- **P5. Reliability is tested, not assumed.** Every stage that touches the job
  lifecycle adds tests that inject faults: stops, signals, kills and races.
  Each stage is also checked on 2-CPU Linux, where race conditions have shown
  up that macOS hides.

## Stages

| # | Document | Summary | Depends on |
|---|---|---|---|
| 1 | `01_positioning_and_packaging.md` | A "where SMAUG fits" page, trimmed dependencies, a wider Python range | none |
| 2 | `02_plain_callable_tools.md` | Tools can be plain Python functions; LangChain becomes optional | 1 |
| 3 | `03_orchestration_core.md` | One event loop, an explicit job state machine, a fault-injection test harness | 2 |
| 4 | `04_scheduler_backends_flux.md` | A scheduler backend interface, SLURM moved behind it, a new Flux backend | 3 |
| 5 | `05_ax_spike.md` | **Decision gate**: show that Ax can meet P1 and P2 for single-objective, constraints and multi-objective | 1 (can run alongside 2-4) |
| 6 | `06_ax_engine_integration.md` | Replace SMAUG's BO internals with an Ax/BoTorch engine at parity | 3, 5 |
| 7 | `07_binary_feasibility_constraints.md` | Learn feasibility from failures (the unknown-constraints brief) | 6 |
| 8 | `08_multi_objective.md` | Multi-objective optimization with one fixed method | 6 (after 7 is preferred) |
| 9 | `09_diagnostics_skills_release.md` | Diagnostics, agent skills, docs, migration and release, for each version | ongoing, finished last |

Why this order:
- Stages 1 and 2 are cheap, lower the barrier to adoption straight away, and
  shrink the code that stage 3 has to restructure.
- Stage 3 removes the class of bugs fixed in December 2026 (loop and thread
  hopping, unshared state, leftover stop flags). It also gives stages 4 and 6
  a clean core to plug into.
- The Ax spike (stage 5) is independent of stages 2-4 and should start early,
  because its result decides what the engine boundary in stage 3 has to
  support.
- Feasibility constraints (stage 7) come before multi-objective (stage 8)
  because they are the higher priority, and because the feasibility weighting
  must also work with multi-objective.

## Decision gates

- **G1, after stage 5 (the Ax spike): go or no-go on Ax as the engine.** The
  criteria are in `05_ax_spike.md`. Possible outcomes:
  - **Go:** stage 6 as written.
  - **Partial:** use Ax only for some pieces, for example multi-objective
    utilities and generation nodes, and keep SMAUG's own BoTorch pipeline
    elsewhere.
  - **No-go:** keep SMAUG's BoTorch pipeline, and implement stages 7 and 8
    directly on BoTorch. The briefs are written to allow that.
- **G2, after stage 3: is the new core stable?** All fault-injection scenarios
  pass, repeatedly, on 2-CPU Linux before stage 4 or 6 build on it.

## Suggested versions

| Version | Contents | Compatibility |
|---|---|---|
| 0.2 | Stages 1-2 | Additive. Old `@tool` toolpacks still load. |
| 0.3 | Stages 3-4 | Internal restructuring. CLI, files and configs unchanged. Flux added. |
| 0.4 | Stage 6 | Same results contract. `optimizer:` knobs mapped or deprecated, with notices. |
| 0.5 | Stage 7 | New optional `feasibility:` block. Old runs resume. |
| 0.6 | Stage 8 | Multiple objectives in run specs. |
| 1.0 | All of the above, after real-world use | Stable file formats, documented. |

## Conventions for each stage document

Each stage document lists:
- the goal;
- what's in and out of scope;
- the design;
- the files to change;
- the steps in order;
- the tests and how the stage will be verified;
- the risks;
- open questions;
- the exit criteria.

Implementation still follows the project rules: a plan is approved before any
code is written; ruff runs on `--preview`; warnings are treated as errors;
coverage stays at or above its current 95%; CI runs on 2-CPU Linux.

## Index of questions for the project owner

Every unanswered question in this roadmap, in one place. Each document has the
full question, with a recommendation where there is one, under "Open questions
for the project owner". When a question is decided, update both places.

| ID | Document | Question | Status |
|---|---|---|---|
| OQ-00.1 | `00_overview.md` | Are principles P1-P5 right as written (especially P2)? | OPEN |
| OQ-00.2 | `00_overview.md` | Version sequence; Flux before the Ax engine? | OPEN |
| OQ-01.1 | `01_positioning_and_packaging.md` | Make `langchain-core` optional in stage 1 or stage 2? | OPEN |
| OQ-02.1 | `02_plain_callable_tools.md` | Support LangChain tools indefinitely, or deprecate them? | OPEN |
| OQ-02.2 | `02_plain_callable_tools.md` | Support `async def` tool functions later? | OPEN |
| OQ-03.1 | `03_orchestration_core.md` | Keep `AsyncSimAgent`/`AsyncSimOptAgent` as APIs, or deprecate? | OPEN |
| OQ-03.2 | `03_orchestration_core.md` | Persist `SUBMITTING`/`CANCEL_REQUESTED`, or map them? | OPEN |
| OQ-03.3 | `03_orchestration_core.md` | GP fit failure: fall back to Sobol, or stop? | OPEN |
| OQ-04.1 | `04_scheduler_backends_flux.md` | Which Flux systems and versions to target first? | OPEN |
| OQ-04.2 | `04_scheduler_backends_flux.md` | Plan a PBS Pro backend now, or later? | OPEN |
| OQ-05.1 | `05_ax_spike.md` | Two-week time box; who reviews the spike report? | OPEN |
| OQ-05.2 | `05_ax_spike.md` | Is Ax's dependency weight acceptable in principle? | OPEN |
| OQ-06.1 | `06_ax_engine_integration.md` | Add `best_predicted` to `status.json`? | OPEN |
| OQ-06.2 | `06_ax_engine_integration.md` | How long to keep the legacy engine? | OPEN |
| OQ-07.1 | `07_binary_feasibility_constraints.md` | Three feasibility stages, or the brief's two? | OPEN |
| OQ-07.2 | `07_binary_feasibility_constraints.md` | Settings under `optimizer.feasibility`, or top level? | OPEN |
| OQ-07.3 | `07_binary_feasibility_constraints.md` | Defer the hard feasibility threshold? | OPEN |
| OQ-08.1 | `08_multi_objective.md` | Partial metrics: all-or-nothing, or per objective? | OPEN |
| OQ-08.2 | `08_multi_objective.md` | Plan constraints on measured outputs as a later stage? | OPEN |
| OQ-08.3 | `08_multi_objective.md` | Keep the 4-objective cap? | OPEN |
| OQ-09.1 | `09_diagnostics_skills_release.md` | JOSS paper in scope? Corresponding author? | OPEN |
| OQ-09.2 | `09_diagnostics_skills_release.md` | Which real campaigns can be public case studies? | OPEN |

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-00.1 [OPEN]** Are principles P1-P5 right as written, especially P2 (only today's
  numerical `optimizer:` knobs stay exposed)?
  - *Recommendation:* Yes. They match SMAUG's original design.
  - *Decision:* _(unanswered)_
- **OQ-00.2 [OPEN]** Is the suggested version sequence (0.2-0.6, then 1.0) acceptable,
  and should Flux (stage 4) ship before the Ax engine (stage 6)?
  - *Recommendation:* Yes, both. Flux depends only on stage 3.
  - *Decision:* _(unanswered)_

## External facts: verification log

The first draft was written without web access, and claims about Ax, BoTorch
and Flux were marked **(verify)**. On 2026-12-20 they were checked against
primary sources: PyPI metadata, Ax's main branch (the source, recipes and
tutorials), the flux-core manual pages, Docker Hub, and an import check against
the installed botorch 0.18.1. Each fact is now marked **(verified 2026-12-20,
source)** where it is used.

| Area | Result |
|---|---|
| Python floor | Ax, BoTorch and torch all need `>=3.11` (gpytorch `>=3.10`). This supports stage 1's `>=3.11`. |
| Ax dependencies and pin | Heavy (pandas, plotly, scikit-learn, sympy, ...); BoTorch pinned to `>=0.18.1,<0.18.2` |
| Ax Client API | `configure_*`, `attach_trial`, `complete_trial`, `mark_trial_failed`, `get_next_trials`, `predict`, `get_pareto_frontier`, `save_to_json_file`/`load_from_json_file` all exist |
| Ax customization | `GenerationStrategy`/`GenerationNode`/`GeneratorSpec`, `SurrogateSpec`/`ModelConfig`, custom `botorch_acqf_class`, and an `external_generation_node` tutorial (relevant to a "partial" outcome of G1) |
| Ax naming | **Correction:** the closed-loop component is `Orchestrator` (formerly `Scheduler`) |
| BoTorch names | qLogNEHVI, `infer_reference_point`, `SingleTaskVariationalGP`, `ModelListGP`, `BraninCurrin`, `DTLZ2`, `Hartmann` all present in 0.18.1 |
| Flux | `--signal=SIG@TIME` (defaults SIGUSR1 and 60 s), `# flux:` directives, `id.dec`/`id.f58plain`, `FLUX_F58_FORCE_ASCII`, the `status` values, `flux cancel`, the `fluxrm/flux-sched` image. **Correction:** there is no `flux job id --to=dec`. |

**Still unverified by design:** how Ax *behaves* in SMAUG's setting. That
covers pending points, transforms, reference-point inference, mapping
SMAUG's knobs, and rebuilding an experiment from records. Only stage 5's
prototypes can show that. The comparison facts for other tools in stage 1's
ecosystem page are checked when that page is written.
