# SMAUG Run Analysis — Schema Reference

Canonical field-level reference for the `smaug-run-analysis` skill. The
`SKILL.md` workflow points here for exact names, values, and formulas. Do not
re-derive these from SMAUG source.

## Run directory layout

A run directory is written at:

```
{workspace}/{run_prefix}_{setup_tool_name}/{run_id}/
```

with `run_id = opt-YYYYMMDD-HHMMSS-NNNN` (NNNN is 4 digits). Per-trial
subdirectories are `trial_NNNN/`.

**Detection rule:** a directory is a run directory iff it contains BOTH
`status.json` and `job_registry.json`.

## status.json

Aggregate snapshot (written periodically and on finish/stop/interrupt).

| Field | Type | Meaning |
|-------|------|---------|
| `run_id` | string | `opt-YYYYMMDD-HHMMSS-NNNN` |
| `setup_tool_name` | string | Setup tool used |
| `goal` | string | `max` or `min` |
| `total_evals` | int | Target number of successful evaluations |
| `completed` | int | Count of trials with status `COMPLETED` |
| `in_flight` | int | Count of `PENDING` + `RUNNING` trials |
| `best_metric` | float \| null | Best metric so far (null if none yet) |
| `best_params` | object \| null | Raw sim-facing params for the best metric |
| `done` | bool | Whether the run finished |
| `error` | string \| null | Error message if the run failed |

Runner-added keys (may be absent):

| Field | Type | Meaning |
|-------|------|---------|
| `finished_at` | string | `YYYY-MM-DD HH:MM:SS`, on normal completion |
| `stopped` | bool | External stop requested |
| `cancelled_jobs` | bool | Jobs were cancelled on stop |
| `interrupted` | bool | KeyboardInterrupt shutdown |

`status.json` carries no per-trial detail and no parameter space; use
`job_registry.json` + `run_spec.json` for those.

## job_registry.json

Source of truth for per-trial state.

Top level:

| Field | Type | Meaning |
|-------|------|---------|
| `version` | int | Registry schema version (currently 1) |
| `workspace` | string | Absolute workspace path |
| `timestamp` | float | Unix epoch when last saved |
| `active_jobs` | object | `job_id` → JobInfo (non-terminal jobs) |
| `completed_jobs` | object | `job_id` → JobInfo (terminal jobs, incl. failures/cancellations) |

JobInfo fields:

| Field | Type | Meaning |
|-------|------|---------|
| `job_id` | string | Scheduler id, or synthetic `setup_failed_<ms>` for setup/submit failures |
| `status` | string | JobStatus value (see below) |
| `setup_tool_name` | string | Setup tool used |
| `submit_time` | float | Unix epoch when submitted |
| `start_time` | float \| null | Set when RUNNING |
| `end_time` | float \| null | Set when terminal |
| `run_dir` | string | Absolute trial run directory |
| `deck_filename` | string | Input deck filename |
| `sim_output_file` | string | Simulation output filename |
| `params` | object | Raw sim-facing parameter dict for this trial |
| `postprocess_tool_name` | string \| null | Postprocess tool name |
| `exit_code` | int \| null | Exit code from the status tool |
| `metric_value` | float \| null | Extracted finite scalar metric (NaN/Inf rejected) |
| `error_message` | string \| null | Failure detail |
| `cancel_reason` | string \| null | Why cancelled (see below) |

## JobStatus values

| Value | Terminal? | Meaning |
|-------|-----------|---------|
| `PENDING` | no | Queued, not running |
| `RUNNING` | no | Currently running |
| `COMPLETED` | yes | Finished successfully |
| `FAILED` | yes (failure) | Generic/unclassified failure |
| `SETUP_FAIL` | yes (failure) | Setup tool failed |
| `SUBMIT_FAIL` | yes (failure) | Submit tool failed |
| `SIMULATION_FAIL` | yes (failure) | Status tool reported the sim failed |
| `METRIC_FAIL` | yes (failure) | Postprocess failed / non-finite metric |
| `CANCELLED` | yes | Job was cancelled (see `cancel_reason`) |
| `UNKNOWN` | no | Status could not be determined |

**Failure set:** `FAILED`, `SETUP_FAIL`, `SUBMIT_FAIL`, `SIMULATION_FAIL`,
`METRIC_FAIL`.

**`cancel_reason` values:**

| Value | Meaning | Benign? |
|-------|---------|---------|
| `user` | Explicit `smaug stop --cancel-sim-jobs` | Yes — deliberate; not resubmitted on resume |
| `orchestrator_walltime` | Signal-driven shutdown (walltime) | Yes — resubmitted on resume |
| `null` | Not cancelled, or legacy/external cancellation | n/a |

## Success vs failure rule

- **Success:** `status == COMPLETED` AND `metric_value` is a finite number.
- **Failed trial:** any failure-set status, OR `COMPLETED` with
  `metric_value: null` (the optimizer downgrades this to a failed trial).
- **Cancelled:** reported separately; `user`/`orchestrator_walltime` are
  benign and should NOT be counted as optimization failures.

## run_spec.json / space

Holds the optimization configuration and, critically, the parameter space
(bounds) needed for normalization.

Top-level keys used by analysis: `goal` (`max`/`min`), `total_evals`,
`init_batch_size`, `max_concurrent_jobs`, `max_total_jobs`, `tick_seconds`,
`run_prefix`, `deck_filename`, `sim_output_file`, `setup_tool_name`,
`postprocess_tool_name`, and `space`.

`space` is a mapping of `param_name` → spec:

```json
{
  "lr":     {"type": "real", "low": 1e-4, "high": 1e-1},
  "steps":  {"type": "int",  "low": 10,   "high": 200},
  "solver": {"type": "cat",  "choices": ["a", "b", "c"]}
}
```

| type | Fields | Encoding |
|------|--------|----------|
| `real` | `low`, `high` | linear normalize to `[0,1]` |
| `int` | `low`, `high` | linear normalize; decode rounds+clamps |
| `cat` | `choices` | `index/(n-1)` → `[0,1]` |

## events.log

Plain text, one line per event (NOT JSON):

```
YYYY-MM-DD HH:MM:SS | message
```

Messages are free-form, often `key=value` fields joined by ` | ` (e.g.
`run_started | run_id=...`, `run_finished | state=completed`,
`stop_flag_written | cancel_jobs=True | cancel_reason=orchestrator_walltime`).
Never full-dump a large log; tail the recent lines.

## Normalization formulas

The GP surrogate and normalized coordinates are NOT persisted, so recompute
normalized coordinates from raw `params` + `run_spec.space`:

- **real / int:** `x = (v - low) / (high - low)`, clamped to `[0, 1]`.
- **cat:** `x = index_of(v, choices) / (len(choices) - 1)`.

A normalized value at/near `0.0` or `1.0` means the param hit its lower/upper
bound (or first/last category).

## Heuristic thresholds

Starting values — adjust with judgment and always state signals as soft.

| Heuristic | Threshold | Notes |
|-----------|-----------|-------|
| Boundary-sticking `eps` | `0.02` | Param normalized within `eps` of 0 or 1 |
| Boundary majority | last `max(3, ceil(recent/2))` completed trials at a bound | Soft flag; SMAUG may legitimately propose on a bound |
| Stagnation window `N` | `N = max(3, ceil(recent_completed / 2))` | No best-so-far improvement over last `N` completed trials |
| Neighbor radius | `0.1` normalized L2 | Count trials within radius of the best point |
| Budget fraction | `completed / total_evals` | Low fraction lowers confidence |

**Confidence rubric (model-free, qualitative — GP NOT persisted):**

- **High:** best is interior (not on a boundary), several neighbors within the
  radius, clear metric gap to runner-ups, budget mostly/fully used, decent
  space coverage.
- **Medium:** some but weak support — few neighbors, modest gap, or partial
  budget.
- **Low:** best sits on/near a boundary, isolated best (no neighbors), tiny
  metric gap, or little budget used / little coverage.

Always caveat: this is a data-only heuristic; the trained GP posterior
(variance/acquisition) is not persisted and was not consulted.
