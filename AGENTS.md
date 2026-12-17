# SMAUG Agent Architecture

## Repository Purpose

SMAUG (Simulation Management and Automation Using Generators) is a framework for automating computational simulation workflows on HPC systems. The repository provides asynchronous agents that manage the complete lifecycle of expensive simulations:

- **Setup**: Generate parameterized input decks/configuration files
- **Submit**: Submit jobs to SLURM schedulers on HPC clusters
- **Monitor**: Track job status asynchronously without blocking
- **Post-process**: Extract scalar metrics from simulation outputs
- **Optimize**: Perform Bayesian optimization over simulation parameter spaces

The framework is designed for computational scientists running parameter studies, design optimization, or uncertainty quantification campaigns where individual simulations may take hours to days to complete.

## Primary Users

The target users are:

1. **Computational Scientists/Engineers**: Researchers running physics simulations (hydrodynamics, materials science, etc.) who need to:
   - Explore large parameter spaces efficiently
   - Optimize design parameters to maximize/minimize objectives
   - Manage hundreds of concurrent SLURM jobs
   - Resume interrupted optimization campaigns

2. **HPC Workflow Developers**: Engineers building automated simulation pipelines who need:
   - Programmatic APIs for job submission and monitoring
   - Integration with existing simulation codes via tool definitions
   - Persistent state management for long-running optimizations
   - CLI tools for production deployment

## Main Goals

The repository aims to:

1. **Maximize HPC Resource Utilization**: Keep compute nodes busy by maintaining a steady pool of concurrent jobs, automatically launching new trials as resources become available.

2. **Enable Efficient Optimization**: Use Bayesian optimization (BoTorch/GPyTorch) with pending-aware acquisition functions to intelligently explore parameter spaces with minimal simulation budget.

3. **Provide Robust State Management**: Persist all job metadata and optimization state to disk, enabling:
   - Resumption of interrupted runs
   - Post-hoc analysis of optimization trajectories
   - Debugging of failed simulations

4. **Support Production Workflows**: Offer both programmatic Python APIs and CLI tools for integration with HPC job schedulers and workflow managers.

5. **Maintain Simulation Code Independence**: Use a standardized tool interface so the framework can work with any simulation code that can be wrapped in Python functions.

## Repo Architecture

### Core Agent Classes

The repository centers on two asynchronous agent classes:

#### `AsyncSimAgent` (`src/smaug/agents/async_simagent.py`)

The foundational agent for managing individual simulation jobs:

- **Purpose**: Submit, monitor, and post-process simulation jobs on SLURM
- **Key Features**:
  - Asynchronous job submission without blocking
  - Background monitoring task that polls SLURM for status updates
  - Persistent job registry (`job_registry.json`) tracking all submitted jobs
  - Concurrent job management with configurable limits
  - Automatic post-processing when jobs complete

- **Tool Interface**: Requires four types of tools (all must be LangChain `@tool` decorated) plus one optional cancel tool. Each run uses exactly one setup tool and one (optional) postprocess tool:
  1. **Setup tool**: Generate input deck (requires `PATH_TO_DECK`, `DECK_FILE` args)
  2. **Submit tool**: Submit jobs to SLURM (requires `PATH_TO_DECK`, `DECK_FILE` args)
  3. **Job status tool**: Query SLURM for job state (requires `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id` args)
  4. **Postprocess tool**: Extract metrics from outputs (requires `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE` args)
  5. **Cancel tool** (optional): Terminate a scheduler job (requires `job_id`; MAY also declare `PATH_TO_OUTPUT`/`SIM_OUTPUT_FILE` for non-SLURM environments). When omitted, `AsyncSimAgent.cancel_job` falls back to a built-in SLURM `scancel`, or local-only bookkeeping if `scancel` is not on PATH.

- **State Management**:
  - `_active_jobs`: Dict mapping `job_id` → `JobInfo` for running jobs
  - `_completed_jobs`: Dict mapping `job_id` → `JobInfo` for finished jobs
  - `job_registry.json`: Persistent JSON file with full job history

#### `AsyncSimOptAgent` (`src/smaug/agents/async_simoptagent.py`)

The optimization orchestrator built on top of `AsyncSimAgent`:

- **Purpose**: Perform asynchronous Bayesian optimization over simulation parameter spaces
- **Key Features**:
  - Batch Bayesian optimization using BoTorch/GPyTorch
  - Pending-aware acquisition (qLogNoisyExpectedImprovement)
  - Sobol initialization for space exploration
  - Gaussian Process surrogate modeling
  - Resume capability for interrupted runs
  - Space change policy for adding/removing parameters on resume

- **Optimization Flow**:
  1. **Initialization**: Submit initial batch of Sobol points for exploration
  2. **Orchestration Loop** (runs in background asyncio task):
     - Poll subagent registry for completed jobs
     - Extract metrics and update GP surrogate
     - Propose new candidates via acquisition function
     - Submit new jobs to maintain concurrency target
     - Repeat until `total_evals` successful completions

- **State Management**:
  - `OptimizationRun`: Container for run configuration and trial history
  - `TrialRecord`: Per-trial state (params, normalized coords, job_id, metric)
  - `_SpaceCodec`: Bidirectional mapping between simulator params and normalized `[0,1]` space
  - Delegates job tracking to owned `AsyncSimAgent` instance

- **Tunable BO Hyperparameters (`optimizer:` run-spec block)**:
  The BoTorch/GPyTorch/Sobol internals are exposed through an optional nested
  `optimizer:` block in the run-spec, parsed into a validated `OptimizerConfig`
  (`AcquisitionConfig` / `ModelConfig` / `SobolConfig`, with
  `LengthscalePriorConfig` under `model`). Omitting the block — or any field —
  reproduces the previously-hardcoded defaults exactly. The block is deep-merged
  on resume and persisted (resolved) into `run_spec.json` / `status.json`.

  The BO pipeline is a **single, deliberately reduced** path: a fixed RBF
  `SingleTaskGP` surrogate + `qLogNoisyExpectedImprovement` acquisition. There is
  **no** kernel selector and **no** acquisition selector. Instead:
  - `optimizer.acquisition`: numerical `optimize_acqf`/qLogNEI knobs
    (`num_restarts`, `raw_samples`, `batch_limit`, `maxiter`, `mc_samples`,
    `prune_baseline`, `cache_root`).
  - `optimizer.model`: GP model knobs — `noise_floor` and `initial_noise`
    (observation noise), `cholesky_jitter` / `cholesky_max_tries` (numerical
    conditioning), and `lengthscale_prior`.
  - `optimizer.model.lengthscale_prior`: **the primary exploration/exploitation
    control.** Shorter prior lengthscales grow the posterior std faster away from
    data (more exploration); longer ones smooth more (more exploitation).
    Supports a friendly form (`median` as a fraction of each parameter's range,
    `confidence` as belief tightness; mapped via `loc = ln(median)`,
    `scale = sqrt(3)/confidence`) or a raw form (`loc`/`scale`); the two are
    mutually exclusive.
  - `optimizer.sobol`: `scramble` and `seed` for the initial Sobol design.

  Note the **noise-floor-vs-jitter** distinction: `noise_floor` is a *modeling*
  statement that smooths the posterior, while `cholesky_jitter` is a purely
  *numerical* device that does not. Reach for jitter first on "not p.d." errors.
  See `docs/surrogate_model.md` for the full treatment.

- **BO Health Diagnostics (`diagnostics:` run-spec block + `bo_diagnostics.json`)**:
  The orchestrator iteratively persists per-tick BO diagnostics — fitted ARD
  lengthscales, noise, outputscale, the retained qLogNEI acquisition value, and
  training-set geometry — to `bo_diagnostics.json` in the run directory (peer of
  `status.json` / `job_registry.json` / `run_spec.json`), written atomically and
  capped/downsampled to bound growth. This is the single source of truth for
  GP-aware health analysis (the general `smaug-run-analysis` path cannot speak to
  GP internals because they were previously not persisted). Persistence is
  controlled by an optional `diagnostics:` block (`DiagnosticsConfig`: `enabled`,
  `max_ticks_retained`, `downsample_factor`), validated and deep-merged on resume
  exactly like `optimizer:`; omission = diagnostics on with defaults.

  The `smaug diagnose` command and the `smaug-bo-health` skill read this file and
  compute diagnostics A-G (lengthscale scale vs. an expected-distance baseline,
  ARD anisotropy, posterior-uncertainty collapse, conditioning, noise floor,
  failure-region feedback, acquisition-optimizer effort), each mapped to a
  concrete exposed `optimizer:` knob + direction. Analysis is a **numpy-only read
  path** (no torch/botorch at analysis time). See
  `docs/surrogate_model_diagnostics.md` for the full treatment.

### Supporting Infrastructure

#### Toolpack System (`src/smaug/toolpack.py`)

Configuration-based tool loading:

- **Purpose**: Define simulation tools in YAML files for reusability
- **Format**: YAML files specify:
  - Tool import paths (e.g., `module.submodule:function_name`)
  - Workspace directories
  - Default filenames and polling intervals
  - SLURM orchestrator settings

- **Validation**: Ensures tools are properly decorated and have required argument schemas
- **Factory Method**: `create_async_simagent()` instantiates agents from toolpack config

#### CLI (`src/smaug/cli.py`)

Command-line interface for production workflows:

- **Commands**:
  - `submit`: Start new optimization run (foreground)
  - `submit-backend`: Submit the run to a SLURM backend (orchestrator runs under `sbatch`)
  - `resume`: Resume interrupted run with optional parameter space changes
  - `resume-backend`: Resume a run on the SLURM backend
  - `status`: Print current run status
  - `logs`: Tail event log (with `--follow` option)
  - `stop`: Request graceful shutdown (with optional job cancellation)
  - `export-csv`: Export trial parameters and metric values to CSV
  - `diagnose`: Evaluate BO health from `bo_diagnostics.json` (lengthscales,
    exploration/exploitation balance, conditioning, noise floor, failure-region
    feedback) and map each signal to a concrete `optimizer:` knob. Renders text
    (default) or structured JSON (`--json`); optional `--out <path>`.

- **Integration**: Designed for use in SLURM batch scripts and workflow managers

#### Orchestrator (`src/smaug/orchestrator/optimize_runner.py`)

Programmatic runner for optimization campaigns:

- **Purpose**: Execute optimization runs without LLM overhead
- **Features**:
  - Loads toolpack and run-spec from YAML
  - Instantiates agents and starts optimization
  - Periodically writes `status.json` and `events.log`
  - Handles external stop requests via `stop.flag` file
  - Supports resume with space change validation

#### Bridge (`src/smaug/tools/bridge.py`, `smaug_bridge/`, `deploy_bridge.py`)

Runs tool code that lives in a separate, writable Python venv (for dependencies
that cannot be installed in the SMAUG venv):

- **`smaug_bridge/`**: Standalone, stdlib-only worker package (Python >= 3.11)
  installed into the secondary venv. `python -m smaug_bridge` reads one JSON request
  (`target: "pkg.mod:fn"`, `kwargs`) from stdin and writes one marked JSON response.
  All other output goes to stderr. It imports nothing from SMAUG.
- **`smaug.tools.bridge`**: Generic tools `setup_bridge`, `submit_bridge`,
  `check_status_bridge`, `post_bridge`, referenced directly from a toolpack. They
  are configured per tool through the run-spec `*_args` control keys
  (`bridge_python`, `bridge_target`, optional `bridge_preamble`,
  `bridge_timeout_s`). The tools strip the control keys, forward everything else
  to the target, strip `SLURM_*`/`SRUN_*` from the worker env, and validate
  results against the tool contract. `PROTOCOL_VERSION` / `RESPONSE_MARKER` are
  duplicated in both packages; a test keeps them in sync.
- **`deploy_bridge.py`** (repo root, run with the SMAUG venv's Python): `install`
  pip-installs `smaug_bridge` into a secondary venv; `check` verifies targets
  through the same launcher the tools use (`--run-spec` checks every `*_args`
  block).
- Tests: `smaug_bridge/tests/test_bridge_worker.py` and
  `tests/test_bridge_tools.py`. User guide: `docs/bridge.md`. Agent skill:
  `agents/skills/smaug-bridge-setup/`.

### Data Flow

```text
┌─────────────────────────────────────────────────────────────┐
│                    AsyncSimOptAgent                         │
│  ┌──────────────────────────────────────────────────────┐  │
│  │  Orchestration Loop (background asyncio task)        │  │
│  │  1. Collect completions from subagent registry       │  │
│  │  2. Update GP surrogate with new data                │  │
│  │  3. Propose candidates via acquisition function      │  │
│  │  4. Submit new jobs via AsyncSimAgent                │  │
│  └──────────────────────────────────────────────────────┘  │
│                           │                                  │
│                           ▼                                  │
│  ┌──────────────────────────────────────────────────────┐  │
│  │  OptimizationRun State                               │  │
│  │  - trials: List[TrialRecord]                         │  │
│  │  - in_flight: Dict[job_id, trial_id]                │  │
│  │  - best_metric, best_params                          │  │
│  │  - codec: _SpaceCodec (param ↔ normalized)          │  │
│  └──────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
                           │
                           │ submit_job()
                           ▼
┌─────────────────────────────────────────────────────────────┐
│                     AsyncSimAgent                           │
│  ┌──────────────────────────────────────────────────────┐  │
│  │  Job Monitor (background asyncio task)               │  │
│  │  1. Poll SLURM via job_status_tool                   │  │
│  │  2. Update JobInfo status (PENDING→RUNNING→COMPLETED)│  │
│  │  3. Run postprocess_tool on completion               │  │
│  │  4. Move to _completed_jobs                          │  │
│  │  5. Save job_registry.json                           │  │
│  └──────────────────────────────────────────────────────┘  │
│                           │                                  │
│                           ▼                                  │
│  ┌──────────────────────────────────────────────────────┐  │
│  │  Job Registry                                        │  │
│  │  - _active_jobs: Dict[job_id, JobInfo]              │  │
│  │  - _completed_jobs: Dict[job_id, JobInfo]           │  │
│  │  - job_registry.json (persistent)                   │  │
│  └──────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────┘
                           │
                           │ invoke tools
                           ▼
┌─────────────────────────────────────────────────────────────┐
│                    Simulation Tools                         │
│  - setup_tool: Generate input deck                          │
│  - submit_tool: Submit to SLURM (returns job_id)            │
│  - job_status_tool: Query SLURM status                      │
│  - postprocess_tool: Extract metric from output             │
└─────────────────────────────────────────────────────────────┘
```

### Key Design Patterns

1. **Standardized Tool Interface**: All tools follow consistent argument naming:
   - Setup/Submit: `PATH_TO_DECK`, `DECK_FILE`
   - Status/Postprocess: `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`
   - Status: `job_id`

2. **Workspace Isolation**: Each agent operates in its own workspace directory, with trial-specific subdirectories for reproducibility

3. **Persistent State**: All critical state (job registry, optimization trials) is written to JSON files for resume capability

4. **Async-First Design**: Uses `asyncio` for non-blocking I/O, enabling efficient monitoring of many concurrent jobs

5. **Separation of Concerns**:
   - `AsyncSimAgent`: Job lifecycle management
   - `AsyncSimOptAgent`: Optimization logic and surrogate modeling
   - Tools: Simulation-specific operations
   - CLI/Orchestrator: Production deployment

### Removed Components

Earlier, experimental LLM-powered agents have been **removed** from the codebase:

- `SimulationAgentD` (formerly `deep_simagent.py`): LLM-powered synchronous agent
- `SimOptimizerAgentD` (formerly `deep_simoptagent.py`): LLM-powered optimization agent

These were experimental implementations using LangChain's `deepagents` package for natural language task interpretation. They no longer exist in `src/smaug/`. The asynchronous agents (`AsyncSimAgent`, `AsyncSimOptAgent`) are the sole, production-ready implementations and must be used for all development. There is no LLM/prompt-driven interface in the current codebase.

### Example Tools

The repository includes an example tool implementation in `src/smaug/tools/`:

- `toy/`: The Branin test function run as a local background "simulation"
  (`toy/branin.py`), with configs in `examples/toy_cli/`. It implements all five
  tools (setup, submit, status, postprocess, cancel) without needing a scheduler
  and is the template for wrapping new simulation codes. Its tests are in
  `tests/test_toy_branin.py`.

Deployments may add site-specific tool packages under `src/smaug/tools/` and
examples under `examples/`. If `AGENTS.internal.md` exists at the repository root,
read it as well; it describes those site-specific packages.
