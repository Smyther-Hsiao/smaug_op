# smaug_bridge Implementation Plan

Branch: `smaug_bridge`

**Status (2026-12-15): implemented and tested; uncommitted on the branch.** See
[Status and results](#status-and-results) at the end.

## Goal

Give public SMAUG a minimal, open-source replacement for the internal khazad_dum
JSON bridge. The bridge lets SMAUG call simulation tools that live in a separate
Python environment, one that SMAUG itself cannot be installed into.

"Equivalent" means equivalent to how khazad_dum is used internally today:

- The toolpack points directly at generic, module-level bridge tools. For example,
  `smaug.tools.khazad_dum.tool_bridge:setup_durin` in
  `smaug/examples/cmf_cli/rm_olles.toolpack.yaml`.
- The bridge configuration travels in the run-spec `*_args` blocks: interpreter
  path, CMF path, and the registry name of the target function. The user writes
  no Python glue on the SMAUG side.
- Each tool call starts one subprocess in the secondary environment, sends one
  JSON request on stdin, and reads one JSON response from stdout.

The deliverables are:

1. `smaug_bridge/`: a standalone, stdlib-only, installable worker package
   (Python >= 3.11).
2. `src/smaug/tools/bridge.py`: the SMAUG-side client plus four generic LangChain
   tools (setup, submit, job status, postprocess).
3. `deploy_bridge.py` at the repo root, with two subcommands. `install` puts
   `smaug_bridge` into a user-specified secondary venv. `check` verifies,
   through SMAUG's own launcher, that SMAUG can reach the user's tool functions.
4. Docs (`docs/bridge.md`, a README pointer) and an agent skill that walks a user
   through deployment and configuration.

The toolpack schema and the agents are not changed.

### Assumption: a writable secondary venv

This mirrors how khazad_dum is used. The secondary environment is a writable
Python venv. It holds the dependencies that cannot (or should not) go into the
SMAUG venv, and the user's tool functions are written for it and importable from
it, normally through `pip install -e` of the user's own package. `smaug_bridge`
is installed into that same venv.

Consequences:

- `deploy_bridge.py install` refuses an interpreter that is not inside a venv
  (`sys.prefix == sys.base_prefix`).
- There are no read-only, `--target`, or `PYTHONPATH`-injection modes.
- Tool targets are resolved by plain import in the secondary venv. If a target
  does not import, `check` reports it.

## Design

### Differences from khazad_dum, and why

| khazad_dum (internal) | smaug_bridge (public) | Reason |
|---|---|---|
| Fixed registries (`SETUPS`, `SUBMITS`, ...) of LANL functions | Dispatch by reference: `"pkg.mod:fn"`, the same syntax as toolpack refs | Removes all LANL code; any importable function works |
| Hardcoded `module use <cmf>/admin && module load cmf` | Optional `bridge_preamble` shell snippet | Not CMF-specific |
| Interpreter path relative to `cmf_path` | Absolute `bridge_python` | Not CMF-specific |
| Response = last stdout line that starts with `{` | The worker reserves the real stdout for the response; everything else goes to stderr | Robust against `print()`, C extensions, and subprocess output in user tools |
| Worker checks each method's return shape | The worker is generic; SMAUG validates the return shapes | Keeps the worker tiny and stable; SMAUG owns the tool contract |
| No version check | `protocol_version` in each request, plus `ping` / `check` commands | Clear errors on mismatch or bad install |

Kept from khazad_dum:

- `SLURM_*` / `SRUN_*` stripping from the worker environment, for the CPU-bind
  fix.
- Per-call subprocess, run via `bash -lc` when a preamble is given.
- `extra="allow"` args schemas. LangChain `@tool` silently drops undeclared
  kwargs (see the `tests/test_arg_routing.py` docstring), so the schema must
  allow extras for arbitrary simulation kwargs to pass through.
- Setup returns an absolute, existing `DECK_PATH`.

### Worker protocol (version 1)

Request on stdin:

```json
{"protocol_version": 1, "method": "call", "target": "pkg.mod:fn",
 "kwargs": {"...": "..."}}
```

`method` is `call` (the default), `ping`, or `check` (with `"targets": [...]`).
SMAUG's `deploy_bridge.py check` uses the `check` method, so it runs through the
same launcher as the tools.

Response on the real stdout: a single line prefixed with the marker
`@@SMAUG_BRIDGE_RESPONSE@@ `, followed by one JSON object:

```json
{"ok": true, "result": <JSON value returned by fn>}
{"ok": false, "error": {"type": "...", "message": "...", "traceback": "..."}}
```

The client takes the last marked line. This replaces khazad_dum's "last line
that starts with `{`" rule. It also stays robust to anything a login shell
prints to stdout before the worker starts, which the worker's own isolation
cannot catch. (Added during implementation.)

The worker lives in `smaug_bridge/worker.py`, and `__main__.py` delegates to it.
Entry points are `python -m smaug_bridge ...` and a `smaug-bridge` console
script:

- no arguments: read one request from stdin and write one marked response.
- `ping`: print the bridge version, protocol version, Python version,
  executable, prefix, and `in_venv`, as indented JSON without the marker.
- `check pkg.mod:fn [...]`: import each target and report whether it resolves to
  a callable. The exit code is 1 if any target fails.

Stdout isolation: at startup the worker duplicates fd 1 to a private fd, then
points fd 1 (and `sys.stdout`) at stderr. User code, C extensions, and child
processes that write to stdout therefore land in stderr. The response is written
only to the private fd.

Return values must be JSON-serializable. Otherwise the worker returns
`ok: false` with `TypeError`.

### SMAUG-side tools (`smaug.tools.bridge`)

There are four module-level `@tool`s:

- `setup_bridge`
- `submit_bridge`
- `check_status_bridge`
- `post_bridge`

Each has an `extra="allow"` args schema declaring the standard contract args.
Each removes the bridge control keys from its kwargs, calls the worker, and
validates the result:

- setup: the result must be a non-empty string path. It is resolved strictly, so
  it must exist, and returned as an absolute path.
- submit: the job id must be a str. An int is accepted and converted to str.
- job status: the result must be a dict with `status` and `exit_code`.
- postprocess: the result must be a dict. The metric checks stay in
  `AsyncSimAgent`, which already accepts `metric` or `result`.

As in the internal version, setup and submit create `PATH_TO_DECK` if it is
missing.

Control keys, read from each tool's `*_args` block:

| Key | Required | Meaning |
|---|---|---|
| `bridge_python` | yes | Absolute path to the secondary interpreter |
| `bridge_target` | yes | `"pkg.mod:fn"` to call in the secondary environment |
| `bridge_preamble` | no | Shell snippet run first, e.g. `module load cmf`. Its stdout is sent to stderr |
| `bridge_timeout_s` | no | Subprocess timeout in seconds; the default is none |

Launch command:

- With a preamble:
  `bash -lc "{ <preamble>; } 1>&2 && exec <python> -m smaug_bridge"`.
- Without a preamble: `[<python>, "-m", "smaug_bridge"]` is run directly, with
  no shell.

A low-level `run_bridge(python, target, kwargs, *, preamble, timeout_s, cwd)`
function and a `BridgeError` exception are public for advanced users.

Example run-spec fragment:

```yaml
setup_args:
  bridge_python: /path/to/sim_env/bin/python
  bridge_preamble: "module load mysim"
  bridge_target: my_sim_tools.setup:make_deck
submit_args:
  bridge_python: /path/to/sim_env/bin/python
  bridge_target: my_sim_tools.submit:sbatch_deck
  job_script: run_job.sh
# ...and likewise for check_status_args / post_args
```

### Deploy script (`deploy_bridge.py`, repo root)

The script runs with the SMAUG venv python and imports `smaug.tools.bridge`.
Both subcommands therefore use exactly the launch path the tools use at run
time: the preamble, `bash -lc`, and the SLURM-stripped environment.

```
python deploy_bridge.py install --python /path/to/sim_venv/bin/python
    [--preamble "module load mysim"] [--editable] [--pip-arg ARG ...] [--dry-run]

python deploy_bridge.py check --python /path/to/sim_venv/bin/python
    [--preamble "..."] pkg.mod:fn [pkg.mod:fn ...]
python deploy_bridge.py check --run-spec my.run.yaml
```

`install`:

1. Checks that the target interpreter exists, is Python 3.11 or newer, is inside
   a venv, and has `pip`.
2. Runs `<python> -m pip install [-e] <repo>/smaug_bridge [pip args]`. The
   install runs after the preamble, when one is given.
3. Pings through the SMAUG launcher and prints the bridge, protocol, and Python
   versions.
4. Prints a ready-to-paste `*_args` YAML snippet.

`--dry-run` prints the commands without running them. The script never creates
or deletes environments. A source checkout is required, and this is documented.

`check` answers the question "can SMAUG see my tools through the installed
bridge?":

- With targets on the command line, it sends a `check` request for each target
  through `run_bridge` and reports, per target, whether it imports and is
  callable. It also reports the bridge and protocol versions.
- With `--run-spec`, it reads the `setup_args`, `submit_args`,
  `check_status_args`, and `post_args` blocks. For each block that has
  `bridge_target`, it checks that target with that block's `bridge_python` and
  `bridge_preamble`. This verifies exactly what the run will call.
- It exits non-zero if any target fails, so it can be used in scripts.

The worker also keeps `python -m smaug_bridge ping|check` for debugging directly
inside the secondary venv. The deploy `check` builds on the same protocol
messages.

## Files

New:

- `smaug_bridge/pyproject.toml`: setuptools backend, `requires-python >=3.11`, no
  dependencies, `smaug-bridge` script, ruff config matching SMAUG.
- `smaug_bridge/README.md`
- `smaug_bridge/src/smaug_bridge/__init__.py`: `__version__`, `PROTOCOL_VERSION`.
- `smaug_bridge/src/smaug_bridge/__main__.py`: the worker and CLI.
- `smaug_bridge/tests/test_worker.py`
- `src/smaug/tools/bridge.py`
- `tests/test_bridge_tools.py`
- `deploy_bridge.py`
- `docs/bridge.md`
- `agents/skills/smaug-bridge-setup/SKILL.md`

Modified:

- `README.md`: a short "Running tools in a separate Python environment" section
  pointing to `docs/bridge.md`, plus an entry in the Documentation list.
- `docs/index.md`: add `bridge` to the User Guide toctree.
- `docs/tool_interface.md`: a one-paragraph pointer to `bridge.md`.
- `AGENTS.md`: a brief mention of `smaug_bridge/` and `smaug.tools.bridge` in the
  architecture section.
- `agents/skills/create-smaug-toolset/SKILL.md`: one line pointing to the new
  skill for the case where the tools live in another environment.

## Steps

- [x] 1. Write the `smaug_bridge` package (worker, `ping`, `check`, stdout
  isolation) and its tests. The worker lives in `smaug_bridge/worker.py`. It
  added the `method` request field and the response marker (see Worker
  protocol), and it line-buffers the redirected stdout so log output stays in
  order.
- [x] 2. Write `src/smaug/tools/bridge.py` and `tests/test_bridge_tools.py`. The
  public helpers are `run_bridge`, `call_bridge`, `ping_bridge`,
  `check_bridge`, `build_command`, and `sanitized_env`.
- [x] 3. Write `deploy_bridge.py` with the `install` and `check` subcommands.
- [x] 4. Write `docs/bridge.md` and update the README, index, tool_interface, and
  AGENTS.md.
- [x] 5. Write the `smaug-bridge-setup` skill. Its flow:
  1. Interview the user about the interpreter, modules/preamble, whether the
     environment is writable, and where their tool functions live.
  2. Run a dry run, then deploy after the user confirms.
  3. Run `ping` and `check`.
  4. Write the toolpack and `*_args`. In practice the skill hands off to
     `smaug-optimization-setup`, seeding the bridge tool refs and `*_args`
     control keys, and the setup parameters it discovered from the setup
     function's signature in the secondary venv.
  5. Hand off to `smaug-optimization-setup`. Afterwards, run
     `deploy_bridge.py check --run-spec`.

  The skill also got a one-line pointer in `create-smaug-toolset`.
- [x] 6. Run ruff and pytest, then report the results (see below).

## Testing and verification

- `smaug_bridge/tests/test_worker.py` runs the worker as a subprocess with
  `PYTHONPATH=smaug_bridge/src`, so no install is needed. It covers:
  - a successful call
  - exception to an `ok: false` response with a traceback
  - a bad target or a non-callable target
  - a non-JSON return value
  - a protocol mismatch
  - `print()` and `os.system("echo ...")` noise ending up in stderr while stdout
    holds only the response
  - `ping` and `check`
- `tests/test_bridge_tools.py`:
  - Each of the four tools against the real worker. It uses `sys.executable` as
    `bridge_python` and a preamble that exports `PYTHONPATH` to the bridge `src`
    and to a temporary module of plain fixture functions, which exercises the
    preamble path.
  - Control-key stripping.
  - Extra kwargs passing through LangChain.
  - Result validation errors.
  - SLURM variable stripping.
  - The no-preamble path.
  - A protocol-version constant match between the client and the worker.
- An end-to-end test: `AsyncSimAgent` with the bridge tools and `*_args` runs a
  local fixture "simulation" through setup, submit, status, and postprocess.
- `deploy_bridge.py`:
  - An `install --dry-run` test, plus rejection of a non-venv interpreter.
  - `check` with targets and with `--run-spec`, against the real worker: passing
    targets, a missing module, a non-callable target, and the non-zero exit.
  - A real install into a temporary `python -m venv`. pip needs network access to
    fetch setuptools under build isolation, so this test is skipped unless an
    environment variable opts in.
- `ruff check` on `src/`, `tests/`, `smaug_bridge/`, and `deploy_bridge.py`.
- Not verified here: a real HPC environment with `module load`. That needs a
  manual check by the user on a cluster.

## Open questions and defaults chosen

- Python interpreter: `./.venv/bin/python` (the smaug_public uv venv), confirmed
  by the user.
- Cancel tool: no bridged cancel tool is included. The run-spec has no
  `cancel_args` block to carry the bridge config, and SMAUG already falls back to
  `scancel`. This matches khazad_dum, which has no cancel either.
- Offline clusters: pip build isolation needs PyPI access to fetch setuptools.
  `--pip-arg=--no-build-isolation` works when the target environment already has
  setuptools; this is documented.
- Build backend: setuptools. It is the most likely backend to already exist in
  HPC environments.
- Internal migration (khazad_dum on top of smaug_bridge) is out of scope.

## Status and results

### Also done (requested during the work)

- `pyyaml>=6.0` and `pytest>=9.0` were added to the `pyproject.toml`
  dependencies. pyyaml was already used by `src/smaug` but was only available as
  a transitive dependency. pytest 9.2.0 was installed into `./.venv`, with the
  user's approval.

### Verification (2026-12-15, `./.venv/bin/python`, Python 3.13.5)

- New tests: `smaug_bridge/tests` plus `tests/test_bridge_tools.py` gave
  41 passed, 1 skipped. The skip is the opt-in real-install test. The first run
  found two bugs in the tests themselves (a `time.sleep` kwargs misuse, and a
  skip check polluted by `sys.path`); both are fixed.
- Full suite: 184 passed, 1 skipped.
- ruff: clean on every new file. The 309 repo-wide findings are pre-existing
  and none are in bridge files.
- A manual end-to-end run (toolpack, then `AsyncSimAgent`, then all four bridge
  tools) completed a trial with the expected metric, with `SLURM_JOB_ID` set in
  the parent environment.

### Not verified

- A real `pip install` into a fresh venv. The test is skipped unless
  `SMAUG_BRIDGE_TEST_INSTALL=1` is set, because it needs PyPI access.
- A real HPC environment with `module load`. The tests simulate the secondary
  venv with the current interpreter and a `PYTHONPATH` preamble.
- The Sphinx build of `docs/bridge.md`: `myst_parser` is not in the venv.
- An end-to-end walk-through of the `smaug-bridge-setup` skill.

### Follow-ups (not started)

- Deferred by the user: `examples/bridge_cli/`, an installable example package of
  plain tool functions (e.g. the toy Branin) with a toolpack and run-spec. The
  opt-in install test could then install and check it instead of `json:dumps`.
- The skill reuses the heading `### Handoff context (from create-smaug-toolset)`,
  because that is what `smaug-optimization-setup` looks for. Consider
  generalizing the heading.
- Consider moving `pytest` and `ruff` into a `[dependency-groups] dev` table.
- Migrate internal khazad_dum onto smaug_bridge. Its registry functions become
  `bridge_target`s.
- Observed but untouched: `AsyncSimAgent` logs "Job monitor started" twice per
  submit (pre-existing).
