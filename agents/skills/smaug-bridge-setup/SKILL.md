---
name: smaug-bridge-setup
description: Use when a SMAUG user's simulation tools need packages that can't (or shouldn't) be installed in the SMAUG venv. Walks them through installing the smaug_bridge worker into a secondary venv with deploy_bridge.py, checking that SMAUG can reach their tool functions, and handing off to smaug-optimization-setup with the bridge tools configured.
---

# SMAUG Bridge Setup

## Overview

Connect SMAUG to tool functions that live in a **secondary Python venv**. The
user's functions are plain Python (no `@tool`), installed in that venv along
with the simulation dependencies. SMAUG reaches them through:

- the generic toolpack tools `smaug.tools.bridge:setup_bridge`,
  `submit_bridge`, `check_status_bridge`, and `post_bridge`;
- the run-spec `*_args` control keys `bridge_python`, `bridge_target`, and
  optionally `bridge_preamble` and `bridge_timeout_s`;
- the stdlib-only `smaug_bridge` worker, installed into the secondary venv by
  `deploy_bridge.py` at the SMAUG repo root.

The full user guide is `$SMAUG_PATH/docs/bridge.md`. Read it before starting.

**Assumptions to confirm with the user:**
- The secondary environment is a writable venv with Python >= 3.11.
- The user's tool package is (or will be) installed in it, usually with
  `pip install -e`. It lives outside the SMAUG and `smaug_bridge` trees.

**Never** install into, create, or modify the user's venvs, and never edit their
tool code, without explicit confirmation. Show the exact command or diff first.

## When to use

- "My simulation tools can't be installed in the SMAUG environment"
- "Call tools from my CMF / site / legacy Python environment"
- `create-smaug-toolset` finds that the simulation code's dependencies conflict
  with SMAUG's (different Python version, pinned stacks, site modules)

## Checklist

Create one todo per phase:
- [ ] Phase 0 — SMAUG checkout and Python
- [ ] Phase 1 — Secondary venv and preamble
- [ ] Phase 2 — Tool functions
- [ ] Phase 3 — Install the bridge
- [ ] Phase 4 — Check the targets
- [ ] Phase 5 — Hand off to smaug-optimization-setup
- [ ] Phase 6 — Final check against the run-spec

## Phase 0 — SMAUG checkout and Python

Ask for the SMAUG checkout path (`$SMAUG_PATH`) if it isn't known. Confirm that
`$SMAUG_PATH/deploy_bridge.py` and `$SMAUG_PATH/smaug_bridge/` exist; the bridge
needs a source checkout. Use the SMAUG venv's Python for every `deploy_bridge.py`
command:

```bash
$SMAUG_PATH/.venv/bin/python -c "import smaug.tools.bridge"
```

## Phase 1 — Secondary venv and preamble

Ask for:
1. **The absolute path to the secondary venv's `python`**
   (e.g. `/path/to/sim_venv/bin/python`). If the user has no venv yet, explain
   that they need one (`python3.11 -m venv /path/to/sim_venv`, then install the
   simulation dependencies). Let them create it, or create it only after they
   confirm.
2. **A preamble**: any shell setup needed before that Python or its packages
   work, typically `module load ...` on HPC systems. It is run under
   `bash -lc`, so login-shell definitions such as `module` are available.
3. Whether all four tools use the same interpreter and preamble. This is
   normally the case, but each `*_args` block can differ.

## Phase 2 — Tool functions

Ask where the user's tool package lives and which function fills each role.
Record each as a `pkg.mod:fn` target:

| Role | Receives (keyword args) | Must return |
|------|-------------------------|-------------|
| setup | `PATH_TO_DECK`, `DECK_FILE`, optimized params, other `setup_args` | deck path (`str`) |
| submit | `PATH_TO_DECK`, `DECK_FILE`, other `submit_args` | job id (`str`, or `int`) |
| job status | `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, `job_id`, other `check_status_args` | `{"status", "exit_code"}` |
| postprocess | `PATH_TO_OUTPUT`, `SIM_OUTPUT_FILE`, other `post_args` | `{"metric": float}` |

Status values are `PENDING`, `RUNNING`, `COMPLETED`, and `FAILED`.

Read the functions and check them against the contract:
- Each function accepts the standard names as keyword arguments, and accepts
  `**kwargs` (or explicitly declares every key it will be sent).
- Return values are JSON-serializable. For example, convert numpy scalars with
  `float(...)`.
- No LangChain decorator and no SMAUG imports are needed. Remove them only with
  the user's approval.

Propose fixes as diffs and apply them only after approval.

If the package isn't importable in the secondary venv yet, propose installing it
and run the command only after the user confirms:

```bash
<preamble> && /path/to/sim_venv/bin/python -m pip install -e /path/to/my_sim_tools
```

**Discover the setup parameters.** SMAUG cannot introspect bridge-hidden
parameters, so read them from the setup function's signature inside the
secondary venv. Use them as the `params` candidates in the Phase 5 handoff:

```bash
/path/to/sim_venv/bin/python -c "import inspect, pkg.mod as m; print(inspect.signature(m.fn))"
```

Also ask about parameters that the function only reads from `**kwargs`.

## Phase 3 — Install the bridge

Show the dry run first:

```bash
cd $SMAUG_PATH
.venv/bin/python deploy_bridge.py install --python /path/to/sim_venv/bin/python \
    --preamble "module load mysim" --dry-run
```

After the user confirms, run the same command without `--dry-run`. The script
refuses interpreters that are older than 3.11, are not in a venv, or lack pip.
On clusters without PyPI access, add `--pip-arg=--no-build-isolation`; this
needs setuptools in the venv. A successful install ends with a ping line that
shows the bridge, protocol, and Python versions.

## Phase 4 — Check the targets

Before any config exists, check the targets directly:

```bash
.venv/bin/python deploy_bridge.py check --python /path/to/sim_venv/bin/python \
    --preamble "module load mysim" \
    my_sim_tools.setup:make_deck my_sim_tools.submit:sbatch_deck \
    my_sim_tools.status:slurm_status my_sim_tools.post:max_velocity
```

Every line must read `OK`. For each `FAIL`, fix the cause and re-run:
- `ModuleNotFoundError`: the package isn't installed in that venv, or it needs
  the preamble.
- `AttributeError`: the function name is wrong.
- `TypeError: ... non-callable`: the target points at something other than a
  function.

## Phase 5 — Hand off to smaug-optimization-setup

Invoke `/smaug-optimization-setup` with a handoff block. Use the standard
handoff heading, which that skill looks for. Set the toolpack tools to the
generic bridge tools, and seed every `*_args` block with its control keys
(handoff field `<block>_args.<key>`):

```
### Handoff context (from create-smaug-toolset)
smaug_path: <SMAUG_PATH>
python_exe: <SMAUG_PATH>/.venv/bin/python
sim_name: <name>
tools:
  setup: smaug.tools.bridge:setup_bridge
  submit: smaug.tools.bridge:submit_bridge
  job_status: smaug.tools.bridge:check_status_bridge
  postprocess: smaug.tools.bridge:post_bridge
setup_args:
  bridge_python: /path/to/sim_venv/bin/python
  bridge_preamble: "module load mysim"        # omit if none
  bridge_target: my_sim_tools.setup:make_deck
submit_args:
  bridge_python: /path/to/sim_venv/bin/python
  bridge_preamble: "module load mysim"
  bridge_target: my_sim_tools.submit:sbatch_deck
  <other fixed submit kwargs, e.g. job_script>
check_status_args:
  bridge_python: /path/to/sim_venv/bin/python
  bridge_preamble: "module load mysim"
  bridge_target: my_sim_tools.status:slurm_status
post_args:
  bridge_python: /path/to/sim_venv/bin/python
  bridge_preamble: "module load mysim"
  bridge_target: my_sim_tools.post:max_velocity
params:                     # from the Phase 2 signature discovery
  <param_a>: {default: <val>, suggested_range: [<lo>, <hi>]}
metric_key: metric
```

Point out to the downstream skill that:
- the bridge tools accept extra kwargs, so every simulation parameter is
  "bridge-hidden" (routing cases 3 and 4);
- the bridge control keys are fixed `*_args` entries and must never be placed in
  `space`;
- the run-spec should set `setup_tool_name: setup_bridge` and
  `postprocess_tool_name: post_bridge`.

## Phase 6 — Final check against the run-spec

After the run-spec is written, verify exactly what the run will call:

```bash
.venv/bin/python deploy_bridge.py check --run-spec <path/to/name.run.yaml>
```

All four blocks must report `OK`. Then hand off to `smaug-job-submission` for a
small smoke test.

## Common issues

| Symptom | Fix |
|---------|-----|
| `smaug_bridge is not installed in this interpreter` | Re-run Phase 3 for that `bridge_python`. |
| `Protocol version mismatch` | SMAUG was updated; re-run `deploy_bridge.py install`. |
| `bridge_python must be an absolute path` | Use the full path; `~` is fine. |
| `non-JSON-serializable value` | Convert return values to plain types. |
| A call hangs | Set `bridge_timeout_s` in that `*_args` block. |
| Jobs submitted from a backend run fail CPU binding | Should not happen: the bridge strips `SLURM_*`/`SRUN_*`. If it does, check the user's submit function for hardcoded allocation variables. |

## References

- User guide: `$SMAUG_PATH/docs/bridge.md`
- Bridge tools: `$SMAUG_PATH/src/smaug/tools/bridge.py`
- Worker: `$SMAUG_PATH/smaug_bridge/src/smaug_bridge/worker.py`
- Deploy script: `$SMAUG_PATH/deploy_bridge.py`
