# SMAUG Optimization Config — Worked Example (Branin)

If `lanl_examples.md` is present alongside this file, read it too; it holds
site-specific worked examples.

Canonical example: the toy Branin tools (`smaug.tools.toy.branin`), which run a
local "simulation" with no SLURM. Reproduced from `examples/toy_cli/branin.*` and
annotated. Following the skill on the Branin tools should produce an equivalent
pair of files.

## `branin.toolpack.yaml`

```yaml
version: 1
workspace: ./async_opt_branin   # relative; resolves under the output dir; NOT created by this skill
sim_agent:
  workspace_subdir: .
  poll_interval: 2
  default_deck_filename: branin_deck.json
  default_output_filename: branin_output.json
tools:
  setup: smaug.tools.toy.branin:setup_branin
  submit: smaug.tools.toy.branin:submit_branin_local
  job_status: smaug.tools.toy.branin:check_branin_status
  postprocess: smaug.tools.toy.branin:branin_metric
  cancel: smaug.tools.toy.branin:cancel_branin_local   # optional
```

Annotations:
- The four required tools are plain `@tool` functions, so `args_schema`
  introspection exposes their real parameters: `setup_branin` has `x1`, `x2`
  and `sleep_seconds` beyond the standard args.
- `x1` and `x2` are therefore case-2 params (discovered, optimized), and
  `sleep_seconds` is a case-1 param (discovered, fixed).
- `cancel` is optional; omit it to use the built-in SLURM `scancel` fallback.
- Do not emit a `slurm_orchestrator` block (deprecated).

## `branin.run.yaml`

```yaml
goal: min
total_evals: 20
init_batch_size: 6
max_concurrent_jobs: 4
tick_seconds: 2.0
setup_tool_name: setup_branin
postprocess_tool_name: branin_metric
run_prefix: branin_opt
deck_filename: branin_deck.json
sim_output_file: branin_output.json
space:
  x1: {type: real, low: -5.0, high: 10.0}
  x2: {type: real, low: 0.0,  high: 15.0}
setup_args:
  sleep_seconds: 2.0   # artificial runtime of each "simulation"
```

Annotations:
- `setup_tool_name`/`postprocess_tool_name` are bare names matching the
  `tools.setup`/`tools.postprocess` refs in the toolpack.
- `x1` and `x2` appear ONLY in `space`, never in a `*_args` block. This
  satisfies the exactly-one-destination invariant.
- `sleep_seconds` is a FIXED value (case 1), so it lives in `setup_args` and
  not in `space`.
- `submit_args`, `check_status_args` and `post_args` are omitted because the
  Branin tools have no extra parameters beyond the standard ones.
- `deck_filename`/`sim_output_file` mirror the toolpack `sim_agent` defaults.
- Branin has three global minima of about 0.397887, so `goal: min` and the
  result is easy to check.
- Tools that hide their real parameters (e.g. a generic bridge using
  `extra="allow"`) need their fixed values declared explicitly in the matching
  `*_args` block (case 3) and their optimized parameters declared by name in
  `space` (case 4).

## Case-mapping walkthrough (how the interview would route each param)

| Item | Case | Where it lands |
|------|------|----------------|
| `x1`, `x2` | 2 (discovered, optimize) | `space` |
| `sleep_seconds` | 1 (discovered, fixed) | `setup_args` |
| a parameter the tool hides, optimized | 4 | `space` |
| a parameter the tool hides, fixed | 3 | the matching `*_args` block |

---

# SMAUG Submit Opt Config — Worked Example (Branin)

Canonical example reproduced from `examples/toy_cli/submit_opt_branin.yaml` and
annotated. Following the skill on a typical HPC system should produce an
equivalent file.

## `submit_opt_branin.yaml`

```yaml
version: 1

# Required SLURM parameters
partition: standard
time: "4:00:00"  # walltime

# Optional SLURM parameters
account: my_account  # SLURM account (uncomment and set if needed)
# reservation: my_reservation  # SLURM reservation (uncomment and set if needed)
qos: standard  # Quality of Service (uncomment and set if needed)
job_name: branin_opt  # Job name (default: auto-generated from run_prefix)

# Resource allocation
nodes: 1  # Number of nodes (default: 1)
ntasks_per_node: 1  # Tasks per node (default: 1)
#cpus_per_task: 110  # CPUs per task (default: 1)

# Environment setup (optional)
# python_executable: /path/to/python  # Python to use (default: sys.executable)
# conda_env: smaug_env  # Conda environment to activate (uncomment if using conda)
module_loads:  # Modules to load before running (uncomment and adjust for your system)
  - python/3.11
env_vars:  # Environment variables to export
  PYTHONUNBUFFERED: "1"

# Advanced options (optional)
signal: "SIGUSR1@60"  # Signal before walltime (default: SIGUSR1@60)
# mail_type: "END,FAIL"  # Email notifications (uncomment and set if needed)
# mail_user: user@example.com  # Email address (uncomment and set if needed)
output_pattern: "orchestrator_%j.out"  # Output file pattern (default: orchestrator_%j.out)
error_pattern: "orchestrator_%j.err"  # Error file pattern (default: orchestrator_%j.err)
```

## Annotations

- **Required fields present**: `version: 1`, `partition: standard`, `time: "4:00:00"`.
- **Optional SLURM fields**: `account`, `qos`, `job_name` are set; `reservation` is
  omitted (not written as commented — the skill omits it entirely; the committed
  example file shows it commented for documentation, but the skill should NOT
  write commented lines).
- **Resource allocation**: `nodes: 1`, `ntasks_per_node: 1` (both defaults, but
  written explicitly for clarity). `cpus_per_task` omitted (not needed for this
  workload).
- **Environment**: `module_loads` with `python/3.11`; `env_vars` with
  `PYTHONUNBUFFERED: "1"`. `python_executable` and `conda_env` omitted (using
  system defaults).
- **Advanced**: `signal` uses default `SIGUSR1@60`. `mail_type`/`mail_user`
  omitted (no email notifications). `output_pattern`/`error_pattern` explicitly
  set to defaults for clarity (skill may omit them since they match defaults).

## Interview Walkthrough (how the skill would collect each field)

| Field | Phase | User Input | Notes |
|-------|-------|------------|-------|
| `version` | 6 | Auto-set to `1` | Not asked |
| `partition` | 1 | `standard` | Required |
| `time` | 1 | `4:00:00` | Required |
| `account` | 2 | `my_account` | Optional, provided |
| `reservation` | 2 | (skipped) | Omitted |
| `qos` | 2 | `standard` | Optional, provided |
| `job_name` | 2 | `branin_opt` | Optional, provided |
| `nodes` | 3 | `1` | Default, explicitly confirmed |
| `ntasks_per_node` | 3 | `1` | Default, explicitly confirmed |
| `cpus_per_task` | 3 | (skipped) | Omitted |
| `python_executable` | 4 | (skipped) | Omitted (default) |
| `conda_env` | 4 | (skipped) | Omitted |
| `module_loads` | 4 | `["python/3.11"]` | Optional, provided |
| `env_vars` | 4 | `{"PYTHONUNBUFFERED": "1"}` | Default included |
| `signal` | 5 | `SIGUSR1@60` | Default, explicitly confirmed |
| `mail_type` | 5 | (skipped) | Omitted |
| `mail_user` | 5 | (skipped) | Omitted (no mail_type) |
| `output_pattern` | 5 | `orchestrator_%j.out` | Default, explicitly confirmed |
| `error_pattern` | 5 | `orchestrator_%j.err` | Default, explicitly confirmed |

## Minimal Example

For a simple run on a cluster with defaults:

```yaml
version: 1
partition: debug
time: "00:30:00"
nodes: 1
ntasks_per_node: 1
env_vars:
  PYTHONUNBUFFERED: "1"
signal: "SIGUSR1@60"
```

## Full Example with Email Notifications

```yaml
version: 1
partition: standard
time: "24:00:00"
account: my_project
qos: high
job_name: my_opt_run
nodes: 2
ntasks_per_node: 4
cpus_per_task: 8
module_loads:
  - gcc/11.2
  - openmpi/4.1
  - python/3.10
env_vars:
  PYTHONUNBUFFERED: "1"
  OMP_NUM_THREADS: "8"
signal: "SIGUSR1@120"
mail_type: "END,FAIL"
mail_user: "user@domain.org"
output_pattern: "orchestrator_%j.out"
error_pattern: "orchestrator_%j.err"
```