# Stage 1: positioning and packaging

> **Work package C1** (track C, can start now). See `00_overview.md`, "Parallel tracks".

## Goal

Make SMAUG easy to justify and easy to install:
- explain plainly where it fits among existing tools;
- remove dependencies it never imports;
- support the Python versions found on HPC systems.

## Scope

In scope:
- A new docs page, "Where SMAUG fits".
- Trimming the runtime dependencies.
- Widening `requires-python`.
- CI tests on more than one Python version.

Out of scope: any change to behavior.

## Findings that motivate this stage (verified in the code, 2026-12-19)

- **Unused dependencies.** 11 of the 22 runtime dependencies are never imported
  by `src/`, `smaug_bridge/`, the tests, the examples or the docs: `deepagents`,
  `h5py`, `httpx`, `langchain`, `langchain-openai`, `langgraph`, `matplotlib`,
  `pandas`, `scikit-image`, `scikit-learn`, `scikit-optimize`.
- **Dev tools as runtime dependencies.** `pip`, `pytest` and `ruff` are listed
  as runtime dependencies.
- **Narrow Python range.** `requires-python = ">=3.13,<3.14"` (`pyproject.toml:11`)
  excludes the 3.11 and 3.12 interpreters common in HPC module stacks.
  `smaug_bridge` already supports 3.11 and later.
- **Actually used:** `botorch`, `gpytorch`, `torch`, `numpy`, `scipy`, `pyyaml`,
  `pydantic` (in `tools/bridge.py`) and `langchain-core` (2 files, until stage 2).

## Design

### 1. The "Where SMAUG fits" page (`docs/ecosystem.md`)

The page contains:
- A one-paragraph statement of the niche, taken from `00_overview.md`.
- A comparison table (to be verified against current versions) covering:
  - Ax and its `Orchestrator` (the closed-loop component formerly called
    `Scheduler`; driven through `IRunner`/`IMetric` and `Client.run_trials`);
  - DeepHyper;
  - libEnsemble;
  - Dakota;
  - Optuna and Ray Tune;
  - workflow managers (Merlin/Maestro, Parsl, FireWorks).

  Its columns:
  - can the driver itself run as a batch job, and survive walltime?
  - state storage (files or a database);
  - scheduler awareness;
  - how users choose the BO method (fixed policy or many choices);
  - diagnostics;
  - multi-objective and constraints support.
- **When to use something else.** Honest guidance, for example:
  - "Use Ax directly if you want to choose acquisition functions."
  - "Use libEnsemble if you need MPI-level ensemble control."
  - "Use Dakota if you need its UQ methods."
- **How SMAUG uses those tools.** BoTorch and GPyTorch today; Ax from stage 6;
  SLURM and Flux from stage 4.

The page is linked from `README.md`, `docs/index.md` and `docs/overview.md`.

### 2. Dependencies

Runtime dependencies (`[project] dependencies`): `botorch`, `gpytorch`,
`torch`, `numpy`, `scipy`, `pyyaml`, `pydantic`, and `langchain-core` until
stage 2 makes it optional. Use lower bounds only, as today, and add an upper
bound only where an API break is known.

Optional extras:

| Extra | Contents |
|---|---|
| `test` | `pytest`, `pytest-cov`, `coverage` (`pytest` moves here) |
| `dev` | `ruff`, plus everything in `test` |
| `docs` | unchanged |
| `langchain` | `langchain-core`, after stage 2 |
| `ax` | `ax-platform` (from stage 6 it becomes a runtime dependency, if gate G1 passes) |

CI keeps installing `.[test]`. The lint step needs `ruff`, so CI installs
`.[dev]` as well (or `ruff` alone).

### 3. Python range

- Set `requires-python = ">=3.11"`. This matches the dependencies'
  minimums **(verified 2026-12-20, PyPI):** ax-platform 1.3.1, botorch 0.18.1
  and torch 2.16.0 all require `>=3.11`, and gpytorch 1.15.2 requires
  `>=3.10`. torch 2.16.0 ships wheels for CPython 3.11-3.15.
- Check that nothing in `src/` needs 3.12 or 3.13 syntax: no PEP 695 `type`
  aliases, no 3.12-only typing features. Ruff's `UP` rules run with
  `target-version` set to the lowest supported version.
- CI runs a test matrix over Python 3.11, 3.12 and 3.13 on ubuntu-latest, and
  runs lint once.

## Files to change

- `pyproject.toml`: dependencies, extras, `requires-python`, and
  `[tool.ruff] target-version`.
- `.github/workflows/smaug_install_test_lint.yml`: the version matrix, and the
  extra install for lint.
- `docs/ecosystem.md` (new), `docs/index.md`, `README.md`,
  `docs/installation.md` (which states "Python 3.13" at `:5`), and the
  "Python 3.13" line in `README.md` (`:236`).

## Steps

1. Trim the dependencies and set up the extras. Install into a clean venv and
   run the whole suite; anything that breaks proves an import we missed.
2. Lower `requires-python` and ruff's target version, then fix any syntax
   problems ruff reports.
3. Add the CI matrix. Run the suite locally in Python 3.11 and 3.12 containers
   (colima) before pushing.
4. Write `docs/ecosystem.md`. Check each competitor fact against current
   upstream documentation, and cite the versions checked.

## Verification

- A clean install of `.[test]` passes the full suite on 3.11, 3.12 and 3.13
  (CI matrix plus local containers).
- `pip install smaug` (with no extras) followed by `smaug --help` and the toy
  Branin example works without any LangChain package except `langchain-core`.
- The docs build passes with `-W`.

## Risks

- Something might use a removed dependency indirectly. The clean-venv run
  catches this.
- torch wheel availability for 3.11 on some HPC platforms. This is documented;
  it isn't something SMAUG controls.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-01.1 [OPEN]** Should `langchain-core` become optional in this stage or in stage 2?
  - *Recommendation:* Stage 2, where it stops being required.
  - *Decision:* _(unanswered)_

## Exit criteria

- The dependency list matches what the code actually imports.
- CI is green on 3.11, 3.12 and 3.13.
- The ecosystem page is published.
