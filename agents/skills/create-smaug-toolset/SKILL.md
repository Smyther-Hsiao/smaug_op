# Create SMAUG Toolset

Guides creation of a complete SMAUG optimization workflow for a simulation code:
the standard SMAUG tools (setup, submit, status, postprocess, optional cancel)
plus the toolpack and run-spec YAML files.

If `reference/lanl_*.md` files are present, read them too; they describe
site-specific tool bridges.

## When to use

- User asks to "create SMAUG tools for [simulation]"
- User wants to "set up optimization workflow for [simulation]"
- User wants to "add new simulation to SMAUG"

## What this skill does

This skill walks through wrapping any simulation code in SMAUG's standard tool
interface, then hands off to `/smaug-optimization-setup` to generate the config.

Workflow:
1. **Discovery** - Understand the simulation (parameters, input deck, outputs)
2. **Setup tool** - Write a `@tool` that renders an input deck from parameters
3. **Submit tool** - Write a `@tool` that launches the job and returns a job id
4. **Status tool** - Write a `@tool` that reports the job state
5. **Postprocess tool** - Write a `@tool` that returns `{"metric": float}`
6. **Cancel tool (optional)** - Write a `@tool` that terminates a job
7. **Generate config** - Call `/smaug-optimization-setup` to create
   `.toolpack.yaml` + `.run.yaml`

If a tool for the code already exists (in this repo or a tool library the user
points to), reuse it instead of writing a new one.

If the simulation code's dependencies can't be installed in the SMAUG venv, write
the tools as plain functions in their own venv and use `/smaug-bridge-setup`
instead (see `docs/bridge.md`).

## The tool contract

All tools are LangChain `@tool`-decorated functions with these required args:

| Tool | Required args | Returns |
|------|---------------|---------|
| setup | `PATH_TO_DECK`, `DECK_FILE` (+ any simulation parameters) | deck path |
| submit | `PATH_TO_DECK`, `DECK_FILE` | job id (string) |
| job status | `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id` | dict with `status` |
| postprocess | `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE` | `{"metric": float}` |
| cancel (optional) | `job_id` | dict (`cancelled`, `error`) |

Status values are `PENDING`, `RUNNING`, `COMPLETED`, `FAILED`. Simulation
parameters that SMAUG should optimize are ordinary keyword arguments of the
setup tool; `smaug-optimization-setup` discovers them by introspection.

## Worked example: toy Branin

`src/smaug/tools/toy/branin.py` is a complete, runnable template. It treats the
2-D Branin function as a local "simulation" (no SLURM needed):

- `setup_branin(x1, x2, PATH_TO_DECK, DECK_FILE, sleep_seconds=2.0)` writes a
  JSON deck holding the parameters.
- `submit_branin_local(PATH_TO_DECK, DECK_FILE, SIM_OUTPUT_FILE)` launches a
  detached subprocess and returns its PID as the job id.
- `check_branin_status(PATH_TO_OUTPUT, SIM_OUTPUT_FILE, job_id)` reports
  `RUNNING` while the process lives, `COMPLETED` if the output file exists
  afterwards, else `FAILED`.
- `branin_metric(PATH_TO_OUTPUT, SIM_OUTPUT_FILE)` reads the output and returns
  `{"metric": value}`.
- `cancel_branin_local(job_id)` sends SIGTERM to the process.

Example configs: `examples/toy_cli/branin.toolpack.yaml`,
`examples/toy_cli/branin.run.yaml`, `examples/toy_cli/submit_opt_branin.yaml`.

## Required information

**Ask the user for:**
1. **SMAUG path** (checkout containing `src/smaug`) and Python executable
2. **Simulation identifier** (e.g. "branin", "sod")
3. **Where the simulation code and its base input deck live**
4. **How jobs are launched** (SLURM `sbatch`, local process, other scheduler)

## Implementation workflow

### Step 1: Discovery

Understand the simulation by reading its documentation and example inputs:
- **Parameters** - which input values can be varied, with defaults and ranges
- **Input deck** - template or generator used to render a deck from parameters
- **Launch command** - script or command that starts a run
- **Output location and format** - what files the run writes, and which file
  signals completion (this becomes `SIM_OUTPUT_FILE`)
- **Metric** - the scalar to optimize (max velocity, peak pressure, ...) and
  how to compute it from the outputs

### Step 2: Setup tool

Write `setup_<name>(<params>, PATH_TO_DECK, DECK_FILE)`. It creates
`PATH_TO_DECK` if needed, writes the deck file there, and returns its path.
Each trial gets its own directory, so write only inside `PATH_TO_DECK`.

### Step 3: Submit tool

Write `submit_<name>(PATH_TO_DECK, DECK_FILE, ...)` that launches the job and
returns the job id as a string. The generic SLURM pattern is to run
`sbatch <job_script>` with the working directory set to `PATH_TO_DECK`, parse
the job id from `Submitted batch job <id>`, and raise on a non-zero exit. For a
local run, start a detached subprocess and return its PID (see Branin).

### Step 4: Status tool

Write `check_<name>_status(PATH_TO_OUTPUT, SIM_OUTPUT_FILE, job_id)`. For SLURM,
query `squeue -j <id>` for live states, fall back to `sacct -j <id>` for
finished jobs, and map the scheduler state onto `PENDING` / `RUNNING` /
`COMPLETED` / `FAILED`. Treat a job as `COMPLETED` only if the scheduler says so
and `SIM_OUTPUT_FILE` exists under `PATH_TO_OUTPUT`.

### Step 5: Postprocess tool

Write `<name>_metric(PATH_TO_OUTPUT, SIM_OUTPUT_FILE)` that parses the output
and returns `{"metric": <float>}`. Raise a clear error if the output is missing
or malformed rather than returning a placeholder value.

### Step 6: Cancel tool (optional)

Write `cancel_<name>(job_id)` (for SLURM, `scancel <id>`); it should be
idempotent. If omitted, SMAUG falls back to a built-in `scancel`.

### Step 7: Generate SMAUG configuration

Pass what you learned to `/smaug-optimization-setup` so the user is never
re-asked for anything already established. Assemble a handoff block using this
labeled format, omitting any field you do not know:

```
### Handoff context (from create-smaug-toolset)
smaug_path: <SMAUG_PATH>
python_exe: <SMAUG_PATH>/.venv/bin/python
sim_name: <name>
tools:                       # dotted refs for the toolpack tools: block
  setup: <module>:setup_<name>
  submit: <module>:submit_<name>
  job_status: <module>:check_<name>_status
  postprocess: <module>:<name>_metric
params:                      # discovered params; user still decides fixed vs optimize
  <param_a>: {default: <val>, unit: <unit>, suggested_range: [<lo>, <hi>]}
  <param_b>: {default: <val>}                  # omit range if none found
metric_key: metric
```

For Branin the refs are `smaug.tools.toy.branin:setup_branin`,
`smaug.tools.toy.branin:submit_branin_local`,
`smaug.tools.toy.branin:check_branin_status`, and
`smaug.tools.toy.branin:branin_metric`.

The downstream skill validates the refs, asks only the genuine design decisions
(which params to optimize and their bounds, goal, budget/concurrency), and
generates `<name>.toolpack.yaml` and `<name>.run.yaml`, validating them with
`load_toolpack()` and `load_run_spec()`.

## Verification

```bash
# 1. Check the tool modules import and are properly decorated
$SMAUG_PATH/.venv/bin/python -c "import <module>"

# 2. Check SMAUG config files exist
ls $SMAUG_PATH/hoard/<name>.toolpack.yaml
ls $SMAUG_PATH/hoard/<name>.run.yaml
```

### Before a test run: where does the simulation run?

`smaug submit` (foreground) executes trials in the toolpack's `workspace`, which
`smaug-optimization-setup` writes as a **relative path under `hoard/`**, inside
the smaug repo checkout. Every trial's decks and outputs land on that
filesystem. **Ask the user first:**

- **Local in-repo smoke test** - fine for a tiny `total_evals` run to prove the
  wiring. Warn that output stays on the repo filesystem and clean up afterward.
- **Scratch-backed run** - for anything larger, hand off to the
  `smaug-job-submission` skill, which owns scratch-target and workspace-symlink
  setup (`<scratch_dir>/<workspace>`) and the `smaug submit-backend` path.

```bash
cd $SMAUG_PATH/hoard
smaug submit --toolpack <name>.toolpack.yaml --run-spec <name>.run.yaml
```

## Common issues

1. **Tool import fails** - check the dotted ref (`module:function`) and that the
   module is importable from the chosen Python executable.
2. **Config validation fails** - ensure tool names match the refs and that every
   non-optimized parameter is in a `*_args` block.
3. **Postprocess returns a bad metric** - check `SIM_OUTPUT_FILE` naming and test
   the parser manually on a completed run's output.
4. **Status check always returns FAILED** - check `SIM_OUTPUT_FILE` naming and
   that the completion marker is written by the simulation itself.

## Next steps

1. Review the new tool code and the generated configs
2. Run a small smoke test, then a production run with higher `total_evals`

## References

- Toy example tools: `$SMAUG_PATH/src/smaug/tools/toy/branin.py`
- Example configs: `$SMAUG_PATH/examples/toy_cli/`
