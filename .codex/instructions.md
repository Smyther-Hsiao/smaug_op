# SMAUG Framework Instructions for Codex CLI

## Overview

SMAUG (Simulation Management and Automation Using Generators) is a framework for automating computational simulation workflows on HPC systems. It provides asynchronous agents that manage the complete lifecycle of expensive simulations:

- **Setup**: Generate parameterized input decks/configuration files
- **Submit**: Submit jobs to SLURM schedulers on HPC clusters
- **Monitor**: Track job status asynchronously without blocking
- **Post-process**: Extract scalar metrics from simulation outputs
- **Optimize**: Perform Bayesian optimization over simulation parameter spaces

## Core Agents

### AsyncSimAgent (`src/smaug/agents/async_simagent.py`)

Foundational agent for managing individual simulation jobs:
- Asynchronous job submission and monitoring
- Persistent job registry (`job_registry.json`)
- Automatic post-processing when jobs complete
- Configurable concurrency limits

### AsyncSimOptAgent (`src/smaug/agents/async_simoptagent.py`)

Optimization orchestrator built on top of AsyncSimAgent:
- Batch Bayesian optimization using BoTorch/GPyTorch
- Pending-aware acquisition (qLogNoisyExpectedImprovement)
- Sobol initialization for space exploration
- Gaussian Process surrogate modeling
- Resume capability for interrupted runs

## Tool Interface

All simulation tools must be LangChain `@tool` decorated and follow standardized argument naming.
Each run uses exactly one setup tool and one (optional) postprocess tool:

- **Setup tool**: `PATH_TO_DECK`, `DECK_FILE` (+ simulation parameters)
- **Submit tool**: `PATH_TO_DECK`, `DECK_FILE` (returns `job_id`)
- **Status tool**: `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id`
- **Postprocess tool**: `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE` (returns `{"metric": float}`)
- **Cancel tool** (optional): `job_id` (MAY also declare `PATH_TO_OUTPUT`/`SIM_OUTPUT_FILE`). Omit to use the built-in SLURM `scancel` fallback.

## Key Files

- **Toolpack YAML** (`<prefix>.toolpack.yaml`): Declares simulation tools and agent defaults
- **Run-spec YAML** (`<prefix>.run.yaml`): Declares optimization problem (parameter space, objective, budget)
- **Submit-opt YAML** (`submit_opt_<prefix>.yaml`): Declares SLURM backend configuration

## Available Skills

Three skills are available for SMAUG workflows:

1. **smaug-optimization-setup**: Generate toolpack + run-spec YAML from existing tools
2. **smaug-submit-opt-setup**: Generate submit-opt YAML for SLURM backend configuration
3. **smaug-job-submission**: Submit optimization run via CLI (frontend or backend)

## Installation

```bash
# Install uv if not already installed
curl -LsSf https://astral.sh/uv/install.sh | sh

# Install SMAUG in development mode
uv pip install -e .
```

## Requirements

- Python 3.13
- uv for package management
- PyTorch, BoTorch, GPyTorch (for optimization)
- LangChain (for tool interface)
- SLURM (for HPC job submission)