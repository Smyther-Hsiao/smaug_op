---
name: smaug-resume-run
description: Use when a SMAUG user wants to resume an existing optimization run — optionally modifying the run-spec (bounds, parameters, budget, concurrency) based on the analysis report and their input — and launch it on the frontend or backend. Also supports resuming with no changes. Generates a minimal override run-spec YAML when modifications are requested.
---

# SMAUG Resume Run

## Overview

Resume an existing `AsyncSimOptAgent` optimization run, optionally with
run-spec modifications, on the frontend (foreground) or backend (SLURM). This
skill closes the optimization loop:

```
smaug-job-submission → smaug-run-analysis → smaug-resume-run → (loops back)
```

It consumes the Markdown analysis report from `smaug-run-analysis` (when
available) plus user input to decide what to change, then writes a **minimal
delta** override run-spec YAML and invokes `smaug resume` / `smaug
resume-backend`. Resuming with NO changes is fully supported (no override YAML).

This skill does NOT: generate the toolpack/original run-spec
(`smaug-optimization-setup`), generate the submit_opt YAML
(`smaug-submit-opt-setup`), author tools (`create-smaug-toolset`), or analyze a
run (`smaug-run-analysis`) — though it OFFERS to invoke `smaug-run-analysis`
when no report exists.

**Field reference:** `reference/resume-schema.md` (resume CLI flags, policy,
merge rules). **Related:** `../shared/reference/schema.md` (run-spec shapes),
`../smaug-run-analysis/reference/analysis-schema.md` (report/state files).
Read them for field-level detail — do not re-derive from source.

## Core Invariant

The override run-spec is a **minimal delta** merged onto the persisted
`run_dir/run_spec.json` — EXCEPT that `merge_run_specs` replaces the parameter
space WHOLESALE. So: non-space fields are true deltas, but if you edit the space
AT ALL, the override's `space` block MUST contain the FULL intended space (every
param), or omitted params are silently dropped. `setup_tool_name` is IMMUTABLE
and can never be changed on resume.

## Resume command quick reference

| | Frontend `resume` | Backend `resume-backend` |
|---|---|---|
| Runs where | Foreground on current node | SLURM batch job |
| `--submit-config` | not accepted | optional (defaults to saved `submit_config.json`) |
| Required | `--toolpack`, `--run-dir` | `--toolpack`, `--run-dir` |
| Session handling | `&` (keep open) or `nohup` (detach) | n/a |

Space-change flags (both commands): `--allow-space-additions`,
`--allow-space-removals`, `--new-param-default <v>` (float in `[0,1]`, default
`0.5`). See `reference/resume-schema.md` for the full policy table.

## Checklist

Create one todo per phase:
- [ ] Phase -1 — Python executable
- [ ] Phase 0 — Locate run directory + report
- [ ] Phase 1 — Decide modifications
- [ ] Phase 2 — Build override delta + map policy flags
- [ ] Phase 3 — Write override YAML + fail-fast validate
- [ ] Phase 4 — Frontend vs backend selection
- [ ] Phase 5 — Execute + monitor

## Workflow

### Phase -1 — Python executable
- Ask for the Python executable where SMAUG is installed. **Suggest
  `./.venv/bin/python`** (the known-good default).
- Verify: `<python> -c "import smaug; print('ok')"`. On failure, report the exact
  error and ask for a corrected path; retry until it succeeds.
- Resolve to an absolute path (`os.path.abspath`) for Phase 3/5 commands.

### Phase 0 — Locate run directory + report
- Ask for the run directory (or a workspace root). A run directory contains BOTH
  `status.json` and `job_registry.json`. If given a workspace root, discover run
  dirs; if several, list them with `run_id` + state and ask which (default to the
  most recent by `run_id` timestamp). If none, report clearly and stop.
- Confirm `run_dir/run_spec.json` exists — it is the REQUIRED merge base. If
  missing, report that resume cannot proceed and stop.
- Auto-locate the analysis report at `./smaug_reports/analysis_<run_id>_*.md`
  (or ask the user for its path).
  - **If a report is found:** read it (especially "Recommended next steps" and
    the parameter/boundary diagnostics) to inform Phase 1 proposals.
  - **If no report is found:** OFFER to generate one by invoking the
    `smaug-run-analysis` skill for this run dir. If the user accepts, invoke it,
    then use the resulting report. If the user declines, proceed with
    user-driven edits only. NEVER silently auto-run analysis.

### Phase 1 — Decide modifications
- If a report is available, summarize its recommended next steps and present them
  as concrete, optional proposals (e.g. widen a boundary-stuck param, add/remove
  a param, raise `total_evals`).
- Ask the user what to change — or nothing. Supported edit categories:
  - **Space bounds** — change `low`/`high` or `choices` of existing params.
  - **Add param(s)** — new `space` entries (requires additions policy).
  - **Remove param(s)** — drop `space` entries (requires removals policy).
  - **Budget / concurrency** — `total_evals`, `init_batch_size`,
    `max_concurrent_jobs`, `max_total_jobs`, `tick_seconds`.
  - **`goal`** — `max`/`min` (WARN: flips the optimization direction; the GP
    history is re-interpreted accordingly).
  - **`postprocess_tool_name`** — change the metric extractor.
  - **`*_args`** — `setup_args` / `submit_args` / `check_status_args` /
    `post_args` (shallow-merged; affect NEW jobs only).
  - **NOT allowed:** `setup_tool_name` (immutable — do not offer it).
- If the user wants NO changes, record "no override" and skip to Phase 4.

### Phase 2 — Build override delta + map policy flags
- Assemble a minimal delta of the changed non-space fields.
- **If the space changes in ANY way** (bounds, add, or remove), build the FULL
  intended `space` block (all params, not just changed ones) — because
  `merge_run_specs` replaces the space wholesale. Read the current space from
  `run_dir/run_spec.json` and apply the edits on top.
- Compute the policy flags from the space diff vs the base space:
  - keys added → `--allow-space-additions`
  - keys removed → `--allow-space-removals`
  - only bounds changed (same keys) → neither flag
  - When additions are used, confirm `--new-param-default` (default `0.5`, must
    be in `[0,1]`).
- Warn about historical-trial consequences (from `reference/resume-schema.md`):
  added dims get `--new-param-default` for existing trials; removed dims are
  ignored on re-encode; benign cancellations (`orchestrator_walltime`, `null`)
  are resubmitted while `user` cancellations stay cancelled.

### Phase 3 — Write override YAML + fail-fast validate
- Skip this phase entirely if there are no changes (no override).
- Generate a timestamp: `<python> -c "from datetime import datetime;
  print(datetime.now().strftime('%Y%m%d_%H%M%S'))"`.
- Write the override to the **submission directory** (the dir containing the
  toolpack + original run-spec) as `resume_<prefix>_<TS>.run.yaml`, where
  `<prefix>` is the run's `run_prefix`. Files may only be written within the
  smaug repository directory (your write sandbox).
- Fail-fast validate the merge exactly as the backend command does — construct a
  throwaway `AsyncSimOptAgent` and call `merge_run_specs(base, override,
  policy)` using the Phase -1 Python:

```bash
<python> - <<'PY'
import yaml
from smaug.orchestrator.optimize_runner import load_run_spec
from smaug.agents.async_simoptagent import AsyncSimOptAgent, SpaceChangePolicy
base = load_run_spec("<run_dir>/run_spec.json")
override = load_run_spec("<submission_dir>/resume_<prefix>_<TS>.run.yaml")
policy = SpaceChangePolicy(
    allow_additions=<True|False>,
    allow_removals=<True|False>,
    default_new_param_normalized=<v>,
)
# Construct minimally; merge_run_specs does not require a live agent loop.
agent = AsyncSimOptAgent.__new__(AsyncSimOptAgent)
merged = AsyncSimOptAgent.merge_run_specs(agent, base, override, policy)
print("merge ok; space keys:", sorted(merged.get("space", {})))
PY
```
  - If `merge_run_specs` cannot be called on a bare instance in the installed
    version, fall back to loading the toolpack and constructing the agent the way
    `resume_main` does (see `src/smaug/orchestrator/optimize_runner.py`), then
    call `agent.merge_run_specs(...)`.
- On `ValueError` (e.g. disallowed add/remove, changed `setup_tool_name`), report
  the exact message, fix the override or policy flags, and re-validate. Do not
  proceed until the merge succeeds.

### Phase 4 — Frontend vs backend selection
- Ask: "Resume on the Frontend (login node) or Backend (SLURM)?" Explain the same
  tradeoff as job submission: frontend for runs exceeding backend walltime;
  backend when walltime suffices / to avoid long login-node processes.
- **Frontend:** ask keep-session-open (background `&`; job dies if the session
  closes) vs detach (`nohup`; survives close).
- **Backend:** resolve `--submit-config`:
  - Default to the saved `run_dir/submit_config.json` if it exists (confirm with
    the user).
  - Otherwise ask for a `submit_opt_*.yaml` path (must be in the submission dir
    and within the write sandbox).
  - If neither is available, explain one is required and stop until provided.

### Phase 5 — Execute + monitor
- Build the command from `reference/resume-schema.md` "Command forms", using the
  absolute Python path, absolute `--run-dir`, and BASENAMES for `--toolpack`,
  `--run-spec` (the override), and `--submit-config` after `cd <submission_dir>`.
- Include `--run-spec resume_<prefix>_<TS>.run.yaml` and the space-change flags
  ONLY if there are changes; omit all of them for a no-change resume.
- Show the full command to the user before running it. Execute with the bash
  tool. Capture and display stdout/stderr.
- Monitoring guidance:
  - Frontend: output goes to `resume_<workspace_name>_<TS>.out` in the
    submission dir; suggest `tail -f`. If keep-open, remind them not to close the
    session; if detach, they may close it safely.
  - Backend: parse and report the SLURM job id + run dir; suggest
    `<python> -m smaug.cli status --run-dir <run_dir>` and
    `<python> -m smaug.cli logs --run-dir <run_dir> --follow`.
  - In all cases, suggest re-running `smaug-run-analysis` after progress to
    re-evaluate.

## Deprecations & Scope

- Does NOT generate the toolpack or original run-spec — use
  `smaug-optimization-setup`.
- Does NOT generate the submit_opt YAML — use `smaug-submit-opt-setup`.
- Does NOT author or scaffold tools — use `create-smaug-toolset`.
- Consumes the analysis report; OFFERS to invoke `smaug-run-analysis` when the
  report is missing, but never silently auto-runs it.
- Only edits the override run-spec; never mutates `run_dir/run_spec.json`
  directly (the resume command re-persists the merged spec itself).

## Common Mistakes

- Trying to change `setup_tool_name` — it is IMMUTABLE; the merge raises
  `ValueError`.
- Writing only the changed space params into an override `space` block — the
  merge replaces the space wholesale, silently dropping omitted params. Space
  overrides MUST be the FULL intended space.
- Adding/removing params without the matching `--allow-space-*` flag — the merge
  raises `ValueError`.
- Forgetting that `*_args` merges are shallow and affect only newly submitted
  jobs, not completed trials.
- Passing `--submit-config` to frontend `resume` — it does not accept it; that
  flag is backend-only.
- Putting the override YAML outside the submission directory — for backend runs
  the sbatch script references it by path.
- Assuming benign cancellations won't rerun — `orchestrator_walltime`/`null`
  cancellations ARE resubmitted; only `user` cancellations stay cancelled.
- Reusing one override filename across resume cycles — use the timestamped
  `resume_<prefix>_<TS>.run.yaml` so prior deltas are not clobbered.

## Reference Files

- `reference/resume-schema.md` — resume/resume-backend CLI flags,
  `SpaceChangePolicy`, merge rules, re-encoding + cancellation behavior, command
  forms.
- `../shared/reference/schema.md` — run-spec field shapes (space types, `*_args`).
- `../smaug-run-analysis/reference/analysis-schema.md` — run directory layout,
  state-file schemas, `cancel_reason` table.
