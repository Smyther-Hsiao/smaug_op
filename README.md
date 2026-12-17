# SMAUG: Simulation Management and Automation Using Generators

[![Coverage Status](https://coveralls.io/repos/github/hickmank/smaug/badge.svg?branch=main)](https://coveralls.io/github/hickmank/smaug?branch=main)
[![pipeline status](https://github.com/hickmank/smaug/actions/workflows/smaug_install_test_lint.yml/badge.svg)](https://github.com/hickmank/smaug/actions)

                           ___====-_  _-====___
                     _--^^^#####//      \\#####^^^--_
                  _-^##########// (    ) \\##########^-_
                 -############//  |\^^^/|  \\############-
               _/############//   ( O  O )   \\############\_
              /#############((     \\_"_/     ))#############\
             -###############\\    .:::::.   //###############-
            -#################\\  .::::::::. //#################-
           -###################\\/::::::::::\//###################-
          _#/|##########/\######(  `::::::'  )######/\##########|\#_
         |/ |#/\#/\#/\/  \#/\##\   `::::'   /##/\#/  \/\#/\#/\#| \|
         '  |/  V  V      V  \#\    `::'    /#/  V      V  V  \|  '
            '                                                  '

A framework for automating computational simulation workflows on HPC systems using asynchronous agents.

## Overview

SMAUG provides production-ready agents for managing the complete lifecycle of expensive simulations:

- **Setup**: Generate parameterized input decks/configuration files
- **Submit**: Submit jobs to SLURM schedulers on HPC clusters  
- **Monitor**: Track job status asynchronously without blocking
- **Post-process**: Extract scalar metrics from simulation outputs
- **Optimize**: Perform Bayesian optimization over simulation parameter spaces

## Key Features

- **Asynchronous Job Management**: Submit and monitor hundreds of concurrent SLURM jobs without blocking
- **Bayesian Optimization**: Efficient parameter space exploration using BoTorch/GPyTorch with pending-aware acquisition
- **Persistent State**: Resume interrupted optimization runs from disk-backed registries
- **Tool-Based Architecture**: Integrate any simulation code via standardized LangChain tool interface
- **Production Ready**: CLI and programmatic APIs for HPC workflow integration

## Core Agents

### AsyncSimAgent

Manages individual simulation jobs on SLURM:

- Asynchronous job submission and monitoring
- Persistent job registry (`job_registry.json`)
- Automatic post-processing when jobs complete
- Configurable concurrency limits

### AsyncSimOptAgent  

Orchestrates Bayesian optimization campaigns:

- Batch optimization with Sobol initialization
- Gaussian Process surrogate modeling
- Pending-aware acquisition (qLogNoisyExpectedImprovement)
- Resume capability with parameter space changes
- Maintains steady pool of concurrent simulations

## Quick Start

### Installation

```bash
# Install uv if not already installed
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install SMAUG in development mode
uv pip install -e .
```

Or using the uv project environment:

```bash
# Create and activate virtual environment
uv venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
uv pip install -e .
```

### Define Tools

Create a toolpack YAML defining your simulation tools:

```yaml
version: 1
workspace: ./my_optimization
sim_agent:
  workspace_subdir: .
  poll_interval: 60
  default_deck_filename: input.in
  default_output_filename: sim.output
tools:
  setup: my_tools.simulation:setup_deck
  submit: my_tools.simulation:submit_slurm
  job_status: my_tools.simulation:check_status
  postprocess: my_tools.simulation:extract_metric
```

### Run Optimization

Create a run specification YAML:

```yaml
setup_tool_name: setup_deck
space:
  param1: {type: real, low: 0.1, high: 10.0}
  param2: {type: int, low: 1, high: 100}
goal: max
total_evals: 50
init_batch_size: 10
max_concurrent_jobs: 20
tick_seconds: 30
```

Submit via CLI:

```bash
smaug submit --toolpack my_tools.yaml --run-spec optimization.yaml
```

Or use the programmatic API:

```python
from smaug.toolpack import load_toolpack
from smaug.agents.async_simoptagent import AsyncSimOptAgent

# Load tools and create agents
tp = load_toolpack("my_tools.yaml")
sim_agent = tp.create_async_simagent()
opt_agent = AsyncSimOptAgent(
    workspace="./optimization",
    sim_agent=sim_agent
)

# Start optimization
run_id = opt_agent.start_run(
    setup_tool_name="setup_deck",
    space_json='{"param1": {"type": "real", "low": 0.1, "high": 10.0}}',
    goal="max",
    total_evals=50,
    # ... other parameters
)
```

## Tool Interface

All simulation tools must be LangChain `@tool` decorated and follow standardized argument naming.
Each run uses exactly one setup tool and one (optional) postprocess tool:

- **Setup tool**: `PATH_TO_DECK`, `DECK_FILE` (+ simulation parameters)
- **Submit tool**: `PATH_TO_DECK`, `DECK_FILE` (returns `job_id`)
- **Status tool**: `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id`
- **Postprocess tool**: `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE` (returns `{"metric": float}`)
- **Cancel tool** (optional): `job_id` (MAY also declare `PATH_TO_OUTPUT`/`SIM_OUTPUT_FILE`). Omit to use the built-in SLURM `scancel` fallback.

See `src/smaug/tools/toy/branin.py` for a complete, runnable example toolset, and
`examples/toy_cli/` for its toolpack and run-spec. That example optimizes the Branin
test function locally, without a scheduler:

```bash
cd examples/toy_cli
smaug submit --toolpack branin.toolpack.yaml --run-spec branin.run.yaml
```

### Running tools in a separate Python environment

If your simulation tools need packages that can't be installed in the SMAUG venv,
keep them in their own venv and call them through the **bridge**. Install the
stdlib-only `smaug_bridge` worker into that venv with `deploy_bridge.py`, point your
toolpack at the generic `smaug.tools.bridge` tools, and name the functions to call
in the run-spec `*_args` blocks:

```bash
.venv/bin/python deploy_bridge.py install --python /path/to/sim_venv/bin/python
.venv/bin/python deploy_bridge.py check --run-spec my.run.yaml
```

See [`docs/bridge.md`](docs/bridge.md) for the full guide.

## CLI Commands

```bash
# Submit new optimization
smaug submit --toolpack tools.yaml --run-spec opt.yaml

# Resume interrupted run
smaug resume --toolpack tools.yaml --run-dir ./run_001

# Monitor status
smaug status --run-dir ./run_001
smaug logs --run-dir ./run_001 --follow

# Stop optimization
smaug stop --run-dir ./run_001 --cancel-sim-jobs

# Export completed-trial params and metrics to CSV
smaug export-csv --run-dir ./run_001
```

## Documentation

Full documentation is built with Sphinx and lives in [`docs/`](docs/).

The standard SMAUG install uses a [uv](https://github.com/astral-sh/uv) virtual
environment created at the repository root (`.venv/`, from `uv venv`; see
[Installation](#installation)). The docs `Makefile` defaults to that
environment's Sphinx (`../.venv/bin/python -m sphinx`), so no extra setup is
needed:

```bash
cd docs
make html   # output in docs/_build/html/index.html
```

To treat warnings as errors (recommended in CI), pass `SPHINXOPTS`:

```bash
make html SPHINXOPTS="-W --keep-going"
```

If your virtual environment lives elsewhere (or you have `sphinx-build` on your
`PATH`), override the builder:

```bash
make html SPHINXBUILD="sphinx-build"          # use PATH sphinx-build
make html VENV_PYTHON="/path/to/.venv/bin/python"  # custom venv location
```

See [AGENTS.md](AGENTS.md) for a condensed architecture overview, and
[`docs/bridge.md`](docs/bridge.md) for running tools that live in a separate Python
environment.

## Requirements

- Python 3.13
- [uv](https://github.com/astral-sh/uv) for package management
- PyTorch, BoTorch, GPyTorch (for optimization)
- LangChain (for tool interface)
- SLURM (for HPC job submission)

## Common Issues

- Error when doing smaug submit, "ImportError: Error importing numpy"
  - Fix: module purge; unset PYTHONPATH

## Copyright

LANL O5216

© 2025. Triad National Security, LLC. All rights reserved.

This program was produced under U.S. Government contract 89233218CNA000001 for Los
Alamos National Laboratory (LANL), which is operated by Triad National Security, LLC
for the U.S. Department of Energy/National Nuclear Security Administration. All rights
in the program are reserved by Triad National Security, LLC, and the U.S. Department
of Energy/National Nuclear Security Administration. The Government is granted for
itself and others acting on its behalf a nonexclusive, paid-up, irrevocable worldwide
license in this material to reproduce, prepare. derivative works, distribute copies to
the public, perform publicly and display publicly, and to permit others to do so.
