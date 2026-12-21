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

## User-experience goal

**A scientist goes from "I have a simulation" to a running, monitored campaign
they can diagnose, mostly by talking to an agent that uses SMAUG's skills,
without learning Bayesian optimization.** Every stage is judged against this
goal. Concretely, it must be obvious how to:
1. install SMAUG, the bridge and the agent skills;
2. write tools that work with SMAUG, or wrap existing scripts as tools;
3. connect those tools to SMAUG (the toolpack) and describe the problem (the
   run spec);
4. check the setup before spending compute;
5. run, monitor, analyze, diagnose and resume.

**Two first-class interfaces.**
- **Agent conversation (expected and most common):** the skills interview the
  user, write the YAML files, run the CLI, and explain the results.
- **Manual (optional, fully supported):** the user writes their own toolpack,
  run spec and resume override YAML, and drives SMAUG from the CLI. This
  includes the `optimizer:` overrides in the run spec, exactly as today.

Both interfaces produce and consume **the same files and commands.** Anything
the agent can do, a user can do by hand, and vice versa. The docs and tests
cover both.

Users describe *the problem* (parameters, objectives, budget, resources) and
SMAUG chooses *the method* by default. Neither interface requires any
decisions about optimization internals, though manual users can make them
through the run spec. Stage 10 (`10_skills_first_onboarding.md`) owns this
goal. The other stages must not add user-facing complexity without going
through contract K5 (see "Parallel tracks").

## Principles (non-negotiable across all stages)

- **P1. Plain-text state only.** Every persisted artifact is human-readable
  ASCII: JSON, YAML, CSV or a log file. SMAUG's own files are the **source of
  truth**. Any third-party engine state (for example an Ax experiment) is
  *derived* from them and can be rebuilt; it is never the only copy.
- **P2. One BO policy, and no tuning required.** SMAUG ships one fixed method
  for each problem class, chosen automatically from the problem's shape (for
  example multi-objective or not). The defaults are meant to be right without
  any tuning.
  - **The `optimizer:` block stays in the run spec, as today**, as optional
    **optimizer overrides**: documented in the run-spec reference, validated,
    deep-merged on resume, and settable by hand from the CLI path.
  - **The agent path doesn't steer users toward them.** The setup skill
    doesn't raise them. `smaug-bo-health` proposes a change only when
    `smaug diagnose` recommends one, and applies it through a resume. Any
    skill sets an override if the user asks for one.
  - **New features keep to the same pattern:** they work automatically, and
    add at most a small, documented override in the `optimizer:` block (for
    example `optimizer.feasibility.enabled`). They never add a choice of
    method.
  - **New problem definitions** (objective directions, optional thresholds)
    are plain run-spec keys. The skills ask about them in plain language.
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
- **P6. Agent-first, manual fully supported.** The agent conversation is the
  expected way most people use SMAUG, and the onboarding work optimizes for
  it. The manual interface (YAML files plus the CLI) is a first-class,
  documented and tested interface, not an internal detail:
  - nothing works *only* through a skill;
  - every run-spec, toolpack, resume and submit-config key is documented;
  - `examples/` holds runnable manual configurations.

  Every CLI command a skill relies on gives deterministic, machine-readable
  output (`--json`), so agents parse results instead of guessing. The same
  commands print readable text for people.

## Stages

The stage documents describe *what* to build. The work is organized into
*work packages* across three parallel tracks (next section). Stage numbers are
for reference, not the order of work.

| # | Document | Summary |
|---|---|---|
| 1 | `01_positioning_and_packaging.md` | A "where SMAUG fits" page, trimmed dependencies, Python 3.11+ |
| 2 | `02_plain_callable_tools.md` | Tools can be plain Python functions; LangChain becomes optional |
| 3 | `03_orchestration_core.md` | One event loop, a job state machine, fault-injection tests |
| 4 | `04_scheduler_backends_flux.md` | A scheduler backend interface, SLURM behind it, plus Flux and a local backend |
| 5 | `05_ax_spike.md` | **Decision gate G1:** can Ax meet P1 and P2? |
| 6 | `06_ax_engine_integration.md` | An Ax/BoTorch engine behind SMAUG's policy, at parity |
| 7 | `07_binary_feasibility_constraints.md` | Learning feasibility from failures. Split into 7a (engine-agnostic) and 7b (integration). |
| 8 | `08_multi_objective.md` | Multi-objective optimization. Split into 8a (problem and files) and 8b (method). |
| 9 | `09_diagnostics_skills_release.md` | The checklist for every release, and the 1.0 work |
| 10 | `10_skills_first_onboarding.md` | User journeys, skills as the main interface, support commands for agents, skill distribution |

## Parallel tracks

There are three tracks, one per developer. Each track owns its files and its
contracts, so the three can merge independently.

| Track | Focus | Work packages, in order |
|---|---|---|
| **A: core and schedulers** | runtime reliability | **A1** stage 3: publish contract K1 *first*, then the harness, persistence, state machine and `Campaign`. **A2** stage 4 (Flux). |
| **B: optimization** | what is learned and proposed | **B1** stage 7a: port the existing internal feasibility implementation into the engine-agnostic `feasibility/` package, fixing its known issues (see stage 7). **B2** stage 7b-1, wiring it into the current BoTorch pipeline (ships before Ax). **B3** stage 8a. **B4** stage 6 (Ax engine, after G1 and G2). **B5** stage 7b-2 (move the feasibility call into `AxPolicy`). **B6** stage 8b. |
| **C: user experience** | learning curve | **C1** stage 1. **C2** stage 2. **C3** stage 10. **C4** stage 9 (continuous). **C5** stage 5, the Ax spike (investigation only, no `src/` changes; done early so G1 is decided before B4). |

**Suggested assignment (OQ-00.3):** the developer already implementing the
constraints brief takes track B, since their work becomes B1 and B2 with no
restart. The other two take A and C. C5 (the spike) is time-boxed and could
equally be done by the project owner.

**What can start now, at the same time:** A1, B1, C1 and C5. There are no
blocking dependencies between them.

### Dependencies between work packages

```text
A1 (K1 published first) --> A2
A1 (K1) ...........................> B4      (B4 also needs G1 and G2)
B1 --> B2 --> (A1: moves along with the code into BoTorchPolicy) --> B5
C5 (spike) --> G1 --> B4 --> B5, B6
B3 --> B6
C2 --> C3 (scaffolding uses plain-function tools)
A2 --> C3 (`smaug doctor` reports the scheduler backend)
```

### Interface contracts (what makes parallel work safe)

Each contract is a small, reviewed module or document. It is frozen once
published and changed only by agreement between the tracks that use it.

| ID | Contract | Owner | Consumers |
|---|---|---|---|
| K1 | `OptimizerPolicy` and `CampaignSnapshot` (`core/policy_api.py`): plain data in, candidates out | A | B |
| K2 | Feasibility API (`src/smaug/feasibility/`): `EvaluationRecord`, `build_training_sets`, `fit_feasibility_models`, `feasibility_weighted_acquisition(base_acqf, models)`. Pure BoTorch, independent of the engine. | B | both policies (current and Ax) |
| K3 | `ToolAdapter` (stage 2) | C | A |
| K4 | `docs/file_formats.md`: every change to a run-directory file schema updates it in the same PR | C | all |
| K5 | **The user-facing settings list**: every key a user (or a skill) may write in a toolpack, run spec or submit config. Adding a key needs track C's review against the user-experience goal. | C | all |
| K6 | `SchedulerBackend` (stage 4) | A | C (`doctor`, skills) |

### Rules for working in parallel

- **Contracts before code.** A1 starts by merging K1 alone, as stub
  interfaces with type-checked examples. B1 starts by merging K2 the same way.
- **Shared-file hot spot: `agents/async_simoptagent.py`.** Track A is taking
  it apart in stage 3. Track B adds **no logic** there. B2's integration is a
  single, flag-guarded call site of about 10 lines around the acquisition
  function, and all feasibility code lives in `src/smaug/feasibility/`. When
  A1 moves the BO code into `BoTorchPolicy`, that call site moves with it.
- **Short-lived branches** off `main` (no more than about a week), PRs into
  `lanl/smaug` with required CI, and one reviewer from another track for any
  PR that touches a contract.
- **A weekly 15-minute sync** to review contract changes and the open
  questions index.

## Public and internal repositories

SMAUG has a public repository (this one) and an internal one. Their histories
are connected. The internal repository adds only internal-only files
(site-specific tool packages, examples and references, release tooling), and
syncing public into internal is currently conflict-free. Every developer
follows these rules to keep it that way:

- **Public first.** Generic work (anything that isn't site-specific) lands in
  the public repository first, through a PR here. The internal repository
  never edits shared files directly.
- **Sync from public into internal** after each public merge to `main`, or at
  least after each release. That's an internal merge request bringing public
  `main` into the internal default branch. It should always merge cleanly; a
  conflict means a shared file was edited internally, and that edit should be
  moved upstream.
- **Upstreaming internal work.** When generic work has been done internally,
  port it to public (keeping the original authors' credit through their own
  PR or `Co-authored-by:` trailers), sync back, and close the internal change
  in favor of the synced one. Don't merge it internally first: that causes
  conflicts at every later sync, and they grow as the shared files change.
- **Keep internal details out of this repository:** internal server names,
  project paths, merge-request links and site-specific package names stay in
  the internal repository.

The feasibility work is the first case of upstreaming internal work: see
stage 7, and OQ-00.5.

## Decision gates

- **G1, after C5 (the Ax spike): go or no-go on Ax as the engine.** The
  criteria are in `05_ax_spike.md`. Possible outcomes:
  - **Go:** B4 as written, and B5/B6 on `AxPolicy`.
  - **Partial:** use Ax for some pieces only.
  - **No-go:** B5 and B6 stay on `BoTorchPolicy`.

  **Track B's feasibility work (B1, B2) doesn't depend on G1**, because K2 is
  engine-agnostic.
- **G2, after A1: is the new core stable?** All fault-injection scenarios pass
  repeatedly on 2-CPU Linux before A2 or B4 build on it.

## Suggested versions

Versions are released as work packages finish. They don't wait for whole
stages.

| Version | Contents | Compatibility |
|---|---|---|
| 0.2 | C1, C2, plus the first C3 pieces (`smaug validate`, skill install) | Additive. Old `@tool` toolpacks still load. |
| 0.3 | B1 and B2 (feasibility learning on the current pipeline) | On automatically, with no user settings. Old runs resume. |
| 0.4 | A1 and A2 (new core, Flux) | Internal restructuring. CLI, files and configs unchanged. |
| 0.5 | B4 and B5 (Ax engine, if G1 is go) | Same results. Each `optimizer:` override is mapped, or deprecated with a notice. |
| 0.6 | B3 and B6 (multi-objective) | Multiple objectives in run specs. |
| 1.0 | Everything above, plus C3/C4 complete and used in practice | Stable file formats and settings list. |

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
| OQ-00.1 | `00_overview.md` | Are principles P1-P6 right as written (especially P2)? | OPEN |
| OQ-00.2 | `00_overview.md` | Version sequence; Flux before the Ax engine? | OPEN |
| OQ-00.3 | `00_overview.md` | Assign tracks as suggested (constraints developer on B)? | OPEN |
| OQ-00.4 | `00_overview.md` | Keep `optimizer:` user-editable, or hide it? | DECIDED 2026-12-20: keep, via the run spec |
| OQ-00.5 | `00_overview.md` | Adopt public-first for the internal feasibility work? | OPEN |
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
| OQ-07.2 | `07_binary_feasibility_constraints.md` | Keep the `optimizer.feasibility.enabled` override? | OPEN |
| OQ-07.3 | `07_binary_feasibility_constraints.md` | Defer the hard feasibility threshold? | OPEN |
| OQ-07.4 | `07_binary_feasibility_constraints.md` | Status and location of the existing constraints code? | ANSWERED 2026-12-21 (internal MR; see stage 7) |
| OQ-07.5 | `07_binary_feasibility_constraints.md` | Sigmoid barrier or soft weighting? Decide by benchmark? | OPEN |
| OQ-08.1 | `08_multi_objective.md` | Partial metrics: all-or-nothing, or per objective? | OPEN |
| OQ-08.2 | `08_multi_objective.md` | Plan constraints on measured outputs as a later stage? | OPEN |
| OQ-08.3 | `08_multi_objective.md` | Keep the 4-objective cap? | OPEN |
| OQ-09.1 | `09_diagnostics_skills_release.md` | JOSS paper in scope? Corresponding author? | OPEN |
| OQ-09.2 | `09_diagnostics_skills_release.md` | Which real campaigns can be public case studies? | OPEN |
| OQ-10.1 | `10_skills_first_onboarding.md` | Which agent harnesses to support first? | OPEN |
| OQ-10.2 | `10_skills_first_onboarding.md` | `smaug skills install`: project or user scope by default? | OPEN |
| OQ-10.3 | `10_skills_first_onboarding.md` | Who takes part in the fresh-user study? | OPEN |

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-00.1 [OPEN]** Are principles P1-P6 right as written, especially P2 (no
  tuning required; `optimizer:` overrides stay in the run spec) and P6
  (agent-first, manual fully supported)?
  - *Recommendation:* Yes. They match SMAUG's original design.
  - *Decision:* _(unanswered)_
- **OQ-00.2 [OPEN]** Is the suggested version sequence (0.2-0.6, then 1.0) acceptable,
  and should Flux (stage 4) ship before the Ax engine (stage 6)?
  - *Recommendation:* Yes, both. Flux depends only on stage 3.
  - *Decision:* _(unanswered)_
- **OQ-00.3 [OPEN]** Should the three tracks be assigned as suggested (the
  constraints developer on track B; the other two developers on tracks A and
  C; the spike, C5, by track C or the project owner)?
  - *Recommendation:* Yes. It keeps the constraints work going with no
    restart.
  - *Decision:* _(unanswered)_
- **OQ-00.4 [DECIDED 2026-12-20]** Should the `optimizer:` settings stay
  user-editable, or be hidden?
  - *Decision:* They stay exposed through the run spec, as today, for users
    who drive SMAUG manually with their own run-spec, toolpack and resume YAML
    from the CLI. The manual interface is optional; agent interaction through
    the skills is the expected, common interface.
- **OQ-00.5 [OPEN]** Should the public-first workflow be adopted for the
  existing internal feasibility work: hold the internal merge request, sync
  public into internal now while it's conflict-free, port the feature to
  public (B1/B2) with the original authors' credit, sync back, then close the
  internal merge request?
  - *Recommendation:* Yes. A trial merge showed that merging the internal
    change first leaves a multi-region conflict in `async_simoptagent.py` at
    the next sync, which grows with track A's restructuring.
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
