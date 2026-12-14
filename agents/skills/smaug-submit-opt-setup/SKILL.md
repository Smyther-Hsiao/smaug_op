---
name: smaug-submit-opt-setup
description: Use when a SMAUG user wants to create the backend submission YAML (submit_opt_*.yaml) for an AsyncSimOptAgent optimization run. This YAML configures SLURM parameters, resource allocation, environment setup, and advanced job submission options for the orchestrator that launches the optimization.
---

# SMAUG Submit Opt Setup

## Overview

Interview a SMAUG user and generate a validated **submit_opt YAML** file for an
`AsyncSimOptAgent` optimization run:

- `submit_opt_<prefix>.yaml` — declares SLURM backend configuration (partition,
  walltime, resource allocation, environment modules, Python/Conda setup, email
  notifications, output patterns, and advanced options).

This skill is the companion to `smaug-optimization-setup`. The optimization setup
skill generates `<prefix>.toolpack.yaml` + `<prefix>.run.yaml`; this skill
generates the third file needed to launch a run via the CLI or orchestrator:
the **submit_opt YAML**.

**Field reference:** `reference/schema.md` (submit_opt schema, annotated).
**Worked example:** `reference/examples.md` (annotated Branin).

## Core Invariant

Every field in the generated YAML must be a valid SMAUG submit_opt field.
Optional fields should be omitted (not written as `null` or commented out)
unless the user explicitly provides a value. The YAML must pass validation
against the schema in `src/smaug/orchestrator/optimize_runner.py` (or equivalent
loader).

## Submit Opt YAML Structure

```yaml
version: 1

# Required SLURM parameters
partition: <str>           # REQUIRED: SLURM partition name
time: "<HH:MM:SS>"         # REQUIRED: walltime (e.g., "4:00:00")

# Optional SLURM parameters
account: <str>             # SLURM account (optional)
reservation: <str>         # SLURM reservation (optional)
qos: <str>                 # Quality of Service (optional)
job_name: <str>            # Job name (default: auto-generated from run_prefix)

# Resource allocation
nodes: <int>               # Number of nodes (default: 1)
ntasks_per_node: <int>     # Tasks per node (default: 1)
cpus_per_task: <int>       # CPUs per task (optional)

# Environment setup (optional)
python_executable: <str>   # Python to use (default: sys.executable)
conda_env: <str>           # Conda environment to activate (optional)
module_loads:              # Modules to load before running (list, optional)
  - <module_name>
env_vars:                  # Environment variables to export (dict, optional)
  <VAR_NAME>: "<value>"

# Advanced options (optional)
signal: "<SIG@sec>"        # Signal before walltime (default: "SIGUSR1@60")
mail_type: <str>           # Email notifications (e.g., "END,FAIL")
mail_user: <str>           # Email address
output_pattern: <str>      # Output file pattern (default: "orchestrator_%j.out")
error_pattern: <str>       # Error file pattern (default: "orchestrator_%j.err")
```

## Checklist

Create one todo per phase:
- [ ] Phase -1 — Python executable (for validation)
- [ ] Phase 0 — Output directory
- [ ] Phase 1 — Required SLURM parameters
- [ ] Phase 2 — Optional SLURM parameters
- [ ] Phase 3 — Resource allocation
- [ ] Phase 4 — Environment setup
- [ ] Phase 5 — Advanced options
- [ ] Phase 6 — Generate file
- [ ] Phase 7 — Validate generated file

## Workflow

### Phase -1 — Python executable
- Ask the user for the path to the Python executable where SMAUG is installed.
- **Suggest `./.venv/bin/python`** as the default.
- Use this Python path for validation in Phase 7.

### Phase 0 — Output directory
- Tell the user that files can only be written **within the smaug repository
  directory** (your write sandbox).
- Ask where to write the YAML file. **Suggest `./hoard`** as the default.
- Create the output directory if it does not already exist.
- The file is written here in Phase 6; the run is later kicked off from here.

### Phase 1 — Required SLURM parameters
- Ask for `partition` (SLURM partition name, e.g., `standard`, `debug`, `gpu`).
- Ask for `time` (walltime in `HH:MM:SS` format, e.g., `4:00:00`, `24:00:00`).
- Both are REQUIRED — do not proceed without them.

### Phase 2 — Optional SLURM parameters
- Ask for `account` (SLURM account, e.g., `my_account`). Skip if not needed.
- Ask for `reservation` (SLURM reservation name). Skip if not needed.
- Ask for `qos` (Quality of Service, e.g., `standard`, `high`). Skip if not needed.
- Ask for `job_name` (job name prefix). **Default: auto-generated from run_prefix**
  (collected in Phase 1 of `smaug-optimization-setup` or ask here if standalone).

### Phase 3 — Resource allocation
- Ask for `nodes` (number of nodes). **Default: 1**.
- Ask for `ntasks_per_node` (tasks per node). **Default: 1**.
- Ask for `cpus_per_task` (CPUs per task). **Optional** — omit if not specified.

### Phase 4 — Environment setup
- Ask for `python_executable` (path to Python). **Default: `sys.executable`** (omit).
- Ask for `conda_env` (conda environment name to activate). **Optional** — omit if not using conda.
- Ask for `module_loads` (list of modules to load, e.g., `python`, `gcc`, `openmpi`).
  **Optional** — omit if no modules needed.
- Ask for `env_vars` (environment variables to export as key-value pairs).
  **Optional** — omit if none. Always include `PYTHONUNBUFFERED: "1"` as a sensible
  default unless user overrides.

### Phase 5 — Advanced options
- Ask for `signal` (signal before walltime, e.g., `SIGUSR1@60`).
  **Default: `SIGUSR1@60`** — include unless user changes it.
- Ask for `mail_type` (SLURM mail type, e.g., `END,FAIL`, `ALL`, `NONE`).
  **Optional** — omit if no email notifications desired.
- Ask for `mail_user` (email address). **Required if `mail_type` is set**.
- Ask for `output_pattern` (stdout file pattern). **Default: `orchestrator_%j.out`**.
- Ask for `error_pattern` (stderr file pattern). **Default: `orchestrator_%j.err`**.

### Phase 6 — Generate file
- Construct the YAML with only the fields the user provided (omit optional fields
  that were skipped — do not write `null` or commented-out lines).
- Write `<output_dir>/submit_opt_<prefix>.yaml` where `<prefix>` matches the
  `run_prefix` from the optimization setup (or ask for it if running standalone).

### Phase 7 — Validate generated file
- Run validation using the Python executable from Phase -1.
- Validation: load the YAML and verify required fields (`version`, `partition`,
  `time`) are present and have valid types. Optionally, use a schema validator
  if one exists in SMAUG (e.g., `smaug.orchestrator.optimize_runner` helpers).
- On error, report the exact failure, offer to fix the offending field(s),
  re-write, and re-validate.
- On success, report the file path (under the output directory) and a short
  summary of the configured submission (partition, walltime, nodes, environment).

## Deprecations & Scope

- This skill ONLY generates the `submit_opt_*.yaml` file.
- It does NOT generate toolpack or run-spec YAMLs (use `smaug-optimization-setup`).
- It does NOT author or scaffold tool functions.
- It does NOT create the run workspace or submit jobs.

## Common Mistakes

- Writing commented-out lines for optional fields — omit them entirely.
- Using invalid walltime format — must be `HH:MM:SS`.
- Forgetting `mail_user` when `mail_type` is set.
- Writing absolute paths for `python_executable` that don't exist on the target
  cluster — prefer relative or standard paths.
- Not including `PYTHONUNBUFFERED: "1"` in `env_vars` (causes buffered output
  issues on HPC).

## Reference Files

- `reference/schema.md` — authoritative field reference with types, defaults,
  and validation rules.
- `reference/examples.md` — annotated worked example (Branin).

## Launching the Run

After generating the `submit_opt_<prefix>.yaml`, launch the backend
orchestrator job with:

```bash
smaug submit-backend --toolpack <prefix>.toolpack.yaml --run-spec <prefix>.run.yaml --submit-config submit_opt_<prefix>.yaml
```

This submits the orchestrator as a SLURM batch job. The submit_opt YAML is
only needed for backend submission; for foreground runs use `smaug submit`
without `--submit-config`.

(End of file - total 179 lines)