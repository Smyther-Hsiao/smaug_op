# SMAUG Resume — Schema & Behavior Reference

Canonical reference for the `smaug-resume-run` skill. The `SKILL.md` workflow
points here for exact CLI flags, policy semantics, and merge rules. Do not
re-derive these from SMAUG source. Verified against `src/smaug/cli.py`,
`src/smaug/orchestrator/optimize_runner.py`, and
`src/smaug/agents/async_simoptagent.py`.

## Resume CLI commands

Two entry points, both ultimately running `resume_main` →
`AsyncSimOptAgent.resume_run`. Invoke via `./.venv/bin/python -m smaug.cli ...`.

### Frontend — `smaug resume` (foreground)

| Flag | Required | Default | Purpose |
|------|----------|---------|---------|
| `--toolpack` | yes | — | Path to toolpack YAML |
| `--run-dir` | yes | — | Existing run directory to resume |
| `--run-spec` | no | — | Override run-spec YAML (delta) merged onto saved spec |
| `--status-interval` | no | `tick_seconds` | Seconds between status.json writes |
| `--allow-space-additions` | no | off | Permit added parameters |
| `--allow-space-removals` | no | off | Permit removed parameters |
| `--new-param-default` | no | `0.5` | Normalized value (`[0,1]`) for added dims on existing trials |

`smaug resume` has NO `--submit-config` — it does not touch SLURM; it runs the
orchestration loop in the foreground on the current node.

### Backend — `smaug resume-backend` (SLURM sbatch)

Same flags as frontend PLUS:

| Flag | Required | Default | Purpose |
|------|----------|---------|---------|
| `--submit-config` | no | saved `run_dir/submit_config.json` | SLURM backend config (`submit_opt_*.yaml`) |

If `--submit-config` is omitted AND no `submit_config.json` exists in the run
dir, the command errors asking for one. `resume-backend` performs a fail-fast
`merge_run_specs` validation on the login node BEFORE submitting the sbatch job.

## SpaceChangePolicy

A dataclass (NOT an enum) with three fields:

| Field | Type | Default | CLI flag |
|-------|------|---------|----------|
| `allow_additions` | bool | `False` | `--allow-space-additions` |
| `allow_removals` | bool | `False` | `--allow-space-removals` |
| `default_new_param_normalized` | float | `0.5` | `--new-param-default` |

Policy combinations:

| additions | removals | Behavior |
|-----------|----------|----------|
| off | off | Space keys must match exactly; any add/remove → `ValueError` |
| on  | off | New params allowed (filled with `--new-param-default`); removals rejected |
| off | on  | Removing params allowed (extra keys ignored on re-encode); additions rejected |
| on  | on  | Both permitted |

## Merge rules (`AsyncSimOptAgent.merge_run_specs`)

- Base = persisted `run_dir/run_spec.json`. Override = the delta YAML passed via
  `--run-spec`. No override → resume with the saved spec unchanged.
- `setup_tool_name` is **IMMUTABLE**. Attempting to change it raises
  `ValueError("Cannot change setup_tool_name when resuming a run")`.
- Scalar/dict fields merged when present in the override: `goal`, `total_evals`,
  `init_batch_size`, `max_concurrent_jobs`, `max_total_jobs`, `tick_seconds`,
  `run_prefix`, `deck_filename`, `sim_output_file`, `postprocess_tool_name`, and
  the four `*_args` blocks.
- `*_args` blocks are **shallow-merged** (override keys win); they apply to
  NEWLY submitted jobs only, not to completed trials.
- **Space is replaced WHOLESALE** when the override contains a `space` block:
  the merged space equals the override's space entirely. Omitted params are
  dropped. Therefore any space edit's override MUST list the FULL intended
  space, not just the changed params.
- Space validation: `added = override_keys - base_keys`,
  `removed = base_keys - override_keys`. Added keys without `allow_additions` →
  `ValueError`; removed keys without `allow_removals` → `ValueError`.
- The merged spec is re-persisted over `run_dir/run_spec.json`, so resumes are
  chainable — the next resume's base is the last merged spec.

## Historical-trial re-encoding (`encode_one_with_policy`, `resume_run`)

On resume, every completed/active trial's raw params are re-encoded to the
(possibly changed) space:

- Added dims: existing trials receive `default_new_param_normalized` (clamped to
  `[0,1]`) for the new dimension.
- Removed dims: extra keys are ignored.
- Out-of-bounds numeric values are clamped before normalization.
- Metadata keys `sim_title` and `job_script` are always filtered regardless of
  policy.
- Encode failure falls back to `[0.5]*dim` with a logged warning (does not abort
  the resume).

## Cancelled-trial resubmission on resume

Trials with `status == CANCELLED` are resubmitted on resume ONLY when
`cancel_reason != "user"`:

| cancel_reason | Resubmitted on resume? |
|---------------|------------------------|
| `user` (explicit `smaug stop --cancel-sim-jobs`) | No — left cancelled |
| `orchestrator_walltime` (signal/walltime shutdown) | Yes |
| `null` (not cancelled / legacy) | Yes (if otherwise re-runnable) |

## Command forms

Frontend, keep session open (job dies if the session closes):
```bash
cd <submission_dir> && ./.venv/bin/python -m smaug.cli resume \
  --toolpack <toolpack_filename> --run-dir <run_dir_abs> \
  [--run-spec <resume_delta_filename>] \
  [--allow-space-additions] [--allow-space-removals] [--new-param-default <v>] \
  &> resume_<workspace_name>_<TS>.out &
```

Frontend, detach (survives session close):
```bash
cd <submission_dir> && nohup ./.venv/bin/python -m smaug.cli resume \
  --toolpack <toolpack_filename> --run-dir <run_dir_abs> \
  [--run-spec <resume_delta_filename>] \
  [--allow-space-additions] [--allow-space-removals] [--new-param-default <v>] \
  &> resume_<workspace_name>_<TS>.out &
```

Backend (SLURM):
```bash
cd <submission_dir> && ./.venv/bin/python -m smaug.cli resume-backend \
  --toolpack <toolpack_filename> --run-dir <run_dir_abs> \
  [--submit-config <submit_opt_filename>] \
  [--run-spec <resume_delta_filename>] \
  [--allow-space-additions] [--allow-space-removals] [--new-param-default <v>]
```

Where `<TS>` is a `YYYYMMDD_HHMMSS` timestamp and `<run_dir_abs>` is the absolute
path to the run directory.

## Related references

- `../../shared/reference/schema.md` — run-spec field shapes (space types,
  `*_args`).
- `../../smaug-run-analysis/reference/analysis-schema.md` — run directory layout,
  state-file schemas, `cancel_reason` table, success/failure rule.
