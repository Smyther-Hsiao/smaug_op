# Toy Branin Optimization (CLI)

This example runs a complete asynchronous Bayesian optimization loop with the
`smaug` CLI on any laptop or workstation. No scheduler or simulation code is
required. The "simulation" is the 2-D [Branin function][branin], evaluated in a
background Python process by the tools in `smaug.tools.toy.branin`.

The optimization minimizes the Branin function over two parameters:

- `x1` (real, `[-5, 10]`)
- `x2` (real, `[0, 15]`)

The function has three global minima with value ~0.3979, e.g. at `(pi, 2.275)`.

Use this example to learn the workflow, and use `smaug/tools/toy/branin.py` as a
template when wrapping your own simulation code.

[branin]: https://www.sfu.ca/~ssurjano/branin.html

## Files in this directory

- `branin.toolpack.yaml`: declares the tools (setup, submit, job_status,
  postprocess, cancel), the base `workspace`, and **AsyncSimAgent** defaults
  (poll interval, filenames).
- `branin.run.yaml`: declares the optimization run (goal, total_evals, initial
  batch, concurrency, tick seconds, parameter space, and `setup_args` such as the
  artificial runtime `sleep_seconds`).
- `branin_override.resume.yaml`: an override run-spec for `smaug resume` that
  narrows the bounds and raises `total_evals`.
- `submit_opt_branin.yaml`: an example backend configuration for
  `smaug submit-backend`, which runs the orchestrator itself under `sbatch`.

## How the toy tools work

- `setup_branin`: writes a JSON deck with `x1`, `x2`, and `sleep_seconds`.
- `submit_branin_local`: launches `python -m smaug.tools.toy.branin` in the
  background and returns its PID as the job id.
- `check_branin_status`: `RUNNING` while the process is alive, then `COMPLETED`
  if the output file exists, otherwise `FAILED`.
- `branin_metric`: reads the output JSON and returns `{"metric": value}`.
- `cancel_branin_local`: sends `SIGTERM` to the process.

A real code would replace `submit_branin_local` with an `sbatch` call and
`check_branin_status` with a `squeue`/`sacct` query; the rest of the workflow
is unchanged.

## Running the optimization

From this directory:

```bash
smaug submit \
  --toolpack branin.toolpack.yaml \
  --run-spec branin.run.yaml
```

With the default settings (20 evaluations, 4 concurrent jobs, 2 s per job) the
run finishes in under a minute. On startup you will see a line like:

```text
Started run_id: opt-YYYYMMDD-HHMMSS-XXXX
```

The run directory is created under the toolpack workspace:

```text
./async_opt_branin/branin_opt_setup_branin/<run_id>/
```

## Inspecting status and logs

```bash
RUN=./async_opt_branin/branin_opt_setup_branin/<run_id>
smaug status --run-dir $RUN
smaug logs --run-dir $RUN --follow
smaug export-csv --run-dir $RUN
smaug diagnose --run-dir $RUN
```

`status.json` reports `best_metric` and `best_params`; a good run gets close to
the known minimum of ~0.3979.

## Resuming with a changed space

```bash
smaug resume \
  --toolpack branin.toolpack.yaml \
  --run-dir $RUN \
  --run-spec branin_override.resume.yaml
```

## Stopping a run

```bash
smaug stop --run-dir $RUN --cancel-sim-jobs
```

This writes a `stop.flag` file in the run directory. The runner detects it on its
next tick, cancels outstanding jobs with `cancel_branin_local`, updates
`status.json`, and exits.

## Clean up

Everything is written under `./async_opt_branin/`. Delete that directory when you
are done.
