---
name: smaug-optimization-setup
description: Use when a SMAUG user wants to set up, scaffold, or generate the configuration YAML (toolpack + run-spec) for an AsyncSimOptAgent optimization run from their existing setup/submit/job_status/postprocess tools.
---

# SMAUG Optimization Setup

## Overview

Interview a SMAUG user and generate a validated pair of config files for an
`AsyncSimOptAgent` optimization run:
- `<prefix>.toolpack.yaml` — declares the simulation tools and agent defaults.
- `<prefix>.run.yaml` — declares the optimization problem (parameter space,
  objective, budget/concurrency, and per-tool argument dicts).

The user already has four LangChain `@tool`-decorated callables
(setup / submit / job_status / postprocess). This skill does NOT author tools,
does NOT generate sbatch/backend submission YAML (a future skill does that), and
does NOT create the run workspace.

**Field reference:** `agents/skills/shared/reference/schema.md` (both YAML schemas, arg
contract, routing table). **Worked example:** `agents/skills/shared/reference/examples.md`
(annotated Branin).
Read them if you need field-level detail — do not re-derive from source.

If `reference/lanl_*.md` files are present, read them too; they describe
site-specific tool bridges.

## Invocation context (handoff)

This skill is often invoked by `create-smaug-toolset`, which has already
discovered the paths, tool refs, and simulation parameters.
**Before starting the interview, check your invocation args for a handoff
block** headed `### Handoff context (from create-smaug-toolset)`. If present,
parse it and treat every field as a pre-filled answer — **validate, don't
re-ask.** The whole point is that the user is never asked for anything an
upstream skill already established.

Handoff field → where it lands:

| Handoff field            | Pre-fills | Phase |
|--------------------------|-----------|-------|
| `python_exe`             | Python executable | -1 |
| `smaug_path`             | write-sandbox root (output dir defaults to `<smaug_path>/hoard`) | 0 |
| `sim_name`               | naming defaults: `run_prefix`, `deck_filename` (`<sim_name>.inp`), `sim_output_file` | 3 |
| `tools.*`                | the four dotted tool refs | 1 |
| `<block>_args.<key>`     | fixed value for `<key>` in the matching `*_args` block (case 3) | 2 |
| `params.<name>`          | candidate space params, with `default` + `suggested_range` | 3 |
| `metric_key`             | context for the postprocess wrapper (informational) | 3 |

With a handoff block, collapse the interview to the genuine design decisions
that discovery cannot settle — ideally **one** consolidated `AskUserQuestion`:
1. which `params` to **optimize** (the rest become fixed `*_args` at their
   `default`), and confirmation of each optimized param's bounds (prefill from
   `suggested_range` when present);
2. objective `goal` (`max`/`min`);
3. budget/concurrency (offer the defaults below);
4. output dir + `workspace` (offer the defaults below).

Still run Phase 1 validation (import each ref) and Phase 5 validation (load the
generated files) even when handed off — pre-filled values must still be proven
to resolve. If NO handoff block is present, run the full interview below
unchanged.

## Core Invariant

Every parameter name lands in **exactly one** of `space` or the four `*_args`
blocks — never both. `*_args` holds FIXED values; `space` holds OPTIMIZED
values (which reach the tools automatically as `params`). Optimized params are
excluded from `setup_args` specifically. Cross-check this before writing files.

## Standard Tool Argument Contract

| Tool         | Required standard args                          |
|--------------|-------------------------------------------------|
| setup        | `PATH_TO_DECK`, `DECK_FILE`                      |
| submit       | `PATH_TO_DECK`, `DECK_FILE`                      |
| job_status   | `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id`    |
| postprocess  | `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`              |
| cancel       | `job_id` (optional; MAY also declare `PATH_TO_OUTPUT`/`SIM_OUTPUT_FILE`) |

## Parameter Routing — the four cases

| # | Exposed by introspection? | User intent | Destination |
|---|---------------------------|-------------|-------------|
| 1 | Yes | Fixed value      | `*_args` block (matching the exposing tool) |
| 2 | Yes | Optimize over it | `space` (NOT in any `*_args`) |
| 3 | No (bridge-hidden) | Fixed value      | `*_args` block (user-declared key, any block) |
| 4 | No (bridge-hidden) | Optimize over it | `space` (arbitrary user-named param) |

Introspection finds cases 1 and 2 (subtract the standard args from a tool's
`args_schema`). Cases 3 and 4 are elicited by explicit questions — the space is
NEVER introspected; types and bounds/choices are user-supplied design decisions.

## Checklist

Create one todo per phase:
- [ ] Phase -1 — Python executable
- [ ] Phase 0 — Output directory
- [ ] Phase 1 — Tool references & validation
- [ ] Phase 2 — Tool-specific args via introspection
- [ ] Phase 3 — Optimization problem intake
- [ ] Phase 4 — Generate files
- [ ] Phase 5 — Validate generated files

## Workflow

### Phase -1 — Python executable
- **If handed off:** use `python_exe` from the handoff block; do not ask.
- Otherwise ask the user for the path to the Python executable where SMAUG is installed.
- **Suggest `./.venv/bin/python`** as the default.
- Use this Python path for all subsequent `python -c` invocations (tool import, validation, file validation).

You will import the user's tool modules during the interview. This is required
for arg discovery (Phase 2) and file validation (Phase 5), and is approved.

### Phase 0 — Output directory
- Tell the user that files can only be written **within the smaug repository
  directory** (your write sandbox).
- Ask where to write the two YAML files. **Suggest `./hoard`** as the default
  (or `<smaug_path>/hoard` when `smaug_path` came from a handoff).
- Create the output directory if it does not already exist.
- The files are written here in Phase 4; the run is later kicked off from here.

### Phase 1 — Tool references & validation
- **If handed off:** take the four dotted refs from `tools.*` instead of asking.
  Still import and validate each one (below) — pre-filled refs must be proven.
- Otherwise ask for the four tool dotted-import refs (setup, submit, job_status,
  postprocess). Each run uses exactly one setup and one postprocess tool
  (scalar refs; postprocess is optional).
- Optionally ask for a `cancel` tool ref (scalar, optional). It requires only
  `job_id` and is used to terminate scheduler jobs on stop/shutdown. If the
  user has no cancel tool, omit the key: the agent falls back to a built-in
  SLURM `scancel` (or local-only bookkeeping if `scancel` is unavailable).
- Import each ref the way the toolpack loader does — `smaug.toolpack._import_ref`
  (supports `module:attr` and `module.attr`).
- Validate each with `smaug.agents.utils._ensure_decorated` and
  `_ensure_tool_has_required_args` against the Standard Tool Argument Contract.
- On any import/validation failure, report the EXACT error and guidance, let the
  user correct the ref, and retry. Fail early — do not proceed with an invalid
  tool.

### Phase 2 — Tool-specific args via introspection
- **If handed off with fixed args:** tools that accept arbitrary extra keyword
  arguments (`extra="allow"`) yield only the standard args under introspection,
  so there is nothing to ask about. Skip the case-1/2 loop and instead seed the
  `*_args` blocks directly from the handoff (case 3), placing each fixed key in
  its matching block.
  Params under `params` are space candidates — defer them to Phase 3, do NOT put
  them in `*_args` yet. Then continue to Phase 3.
- For each imported tool, introspect its schema with
  `smaug.agents.utils._field_list_from_args_schema(tool.args_schema)` and
  subtract that tool's standard args. The remainder are the **discovered**
  tool-specific params (case 1 or 2 candidates), each with any tool-defined
  default.
- For each discovered param, ask: **fixed value, or optimize over it?**
  - **Fixed (case 1):** prompt for a value (prefill the tool-defined default if
    present) and place it in the `*_args` block matching the exposing tool
    (`setup_args` / `submit_args` / `check_status_args` / `post_args`).
  - **Optimize (case 2):** record the name for Phase 3; do NOT create a `*_args`
    entry for it.
- Ask whether there are any **hidden fixed parameters** (case 3) the bridge does
  not expose. For each, collect key, value, and which `*_args` block it belongs
  to (any of the four is allowed).

### Phase 3 — Optimization problem intake (user supplies the space)
- **Parameter space (NOT introspected).** Built from: params flagged for
  optimization in Phase 2 (case 2), plus arbitrary user-named params never
  exposed by introspection (case 4). For each, ask for the name (if not already
  known), `type` (`real` / `int` / `cat`), and `low`/`high` (real/int) or
  `choices` (cat). Build the `space` mapping.
- **If handed off:** the candidate params are `params.*`. Ask (ideally in one
  consolidated question) which to **optimize** — those go in `space`, prefilling
  `low`/`high` from each param's `suggested_range` when present for the user to
  confirm. Every non-optimized param becomes a FIXED entry in `setup_args` at its
  `default`. Enforce the Core Invariant: a param is in `space` XOR a `*_args`
  block, never both.
- **Objective:** ask `goal` (`max`/`min`) and which postprocess tool produces
  the scalar metric → `postprocess_tool_name`. Set `setup_tool_name` from
  Phase 1.
- **Filenames / naming:** `deck_filename`, `sim_output_file`, `run_prefix`, and
  the toolpack `workspace`.
  - `sim_output_file` serves two roles: (1) **completion marker** —
    the status tool keys COMPLETED on its existence under
    `PATH_TO_OUTPUT` (or a tool-specific subdirectory); (2) **postprocess input** — IF your post tool reads
    a single file (e.g., a results CSV), this is its name. If your
    post tool instead reads from a dump directory of many files,
    `sim_output_file` is ONLY the sentinel (a file the simulation writes when
    it finishes).
  - `workspace` must be a **relative** path (e.g. `./async_opt_branin`) resolving
    under the Phase 0 output directory. Write it verbatim; do NOT create it.
  - `sim_agent.workspace_subdir` is always `"."` (fixed).
- **Budget / concurrency (suggest defaults):** `total_evals` (8),
  `init_batch_size` (4), `max_concurrent_jobs` (6), `max_total_jobs` (10,
  optional), `tick_seconds` (15.0).
  - **GP constraint:** `init_batch_size` must be >= max(3, dim+1) where dim is the
    number of parameters in `space`. For a 1-D space, minimum is 3. If the user's
    requested batch size violates this, surface the constraint and suggest the
    minimum.
- **BO hyperparameters (optional `optimizer:` block).** By default, OMIT this
  block entirely — the defaults reproduce SMAUG's standard BoTorch/GPyTorch/Sobol
  behavior. Only emit it if the user explicitly wants to tune the optimizer.
  The pipeline is fixed (RBF `SingleTaskGP` + `qLogNoisyExpectedImprovement`);
  there is NO kernel or acquisition selector. Sub-blocks:
  - `optimizer.acquisition`: `num_restarts` (20), `raw_samples` (512),
    `batch_limit` (5), `maxiter` (250), `mc_samples` (null; power-of-two if set),
    `prune_baseline` (true), `cache_root` (true).
  - `optimizer.model`: `noise_floor` (1e-4), `initial_noise` (1e-3),
    `cholesky_jitter` (1e-4), `cholesky_max_tries` (8), and `lengthscale_prior`.
  - `optimizer.model.lengthscale_prior`: **the primary explore/exploit control.**
    Friendly form `median` (fraction of each param's range) + `confidence`
    (belief tightness); OR raw form `loc`/`scale` (mutually exclusive). Shorter
    `median` = more exploration; longer = more exploitation. Omit for the
    BoTorch default.
  - `optimizer.sobol`: `scramble` (true), `seed` (null).
  Note: `noise_floor` is a *modeling* knob (smooths the posterior);
  `cholesky_jitter` is a *numerical* knob (conditioning only). Reach for jitter
  first on "not p.d." errors. See `docs/surrogate_model.md`.

### Phase 4 — Generate files
- **Cross-check first:** confirm no parameter name appears in both `space` and
  any `*_args` block. If a collision exists, surface it and have the user decide
  which side owns the parameter before writing.
- Write `<output_dir>/<prefix>.toolpack.yaml` with `version`, `workspace`,
  `sim_agent` (`workspace_subdir: "."`, `poll_interval`, `default_deck_filename`,
  `default_output_filename`), and `tools`. **Omit `slurm_orchestrator`
  silently** (deprecated). **Always set `workspace_subdir: "."` — do not ask the user.**
- Write `<output_dir>/<prefix>.run.yaml` with the fields collected in Phases 2–3.
- See `agents/skills/shared/reference/schema.md` for exact field shapes and
  `agents/skills/shared/reference/examples.md` for a fullest-form example.

### Phase 5 — Validate generated files
- Run `smaug.toolpack.load_toolpack()` on the generated toolpack and
  `smaug.orchestrator.optimize_runner.load_run_spec()` on the generated run-spec
  **using the Python executable from Phase -1**. Confirm all tool refs resolve.
- On error, report the exact failure, offer to fix the offending field(s),
  re-write, and re-validate. On success, report the two file paths (under the
  output directory) and a short summary of the configured run (goal, space,
  budget, tool refs).

## Deprecations & Scope

- NEVER emit `slurm_orchestrator` into a generated toolpack (deprecated).
- Backend/sbatch submission YAML is OUT OF SCOPE (future separate skill).
- Do NOT author or scaffold tool functions; the four tools must already exist.
- Do NOT generate resume/override run-specs.

## Common Mistakes

- Putting an optimized parameter in both `space` and `setup_args` — it belongs
  ONLY in `space`. Run the Phase 4 cross-check.
- Writing a `slurm_orchestrator` block because the example file has one — omit it.
- Writing an absolute `workspace` path, or creating the workspace directory —
  it must be relative and is created later by a different skill.
- Using dotted refs for `setup_tool_name`/`postprocess_tool_name` — those are
  bare function names.
- Skipping validation (Phase 5) — the generated files MUST pass
  `load_toolpack()` and `load_run_spec()`.
