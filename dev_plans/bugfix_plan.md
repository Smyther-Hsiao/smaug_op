# Plan: fix the bugs found while raising test coverage

## Goal

Fix the defects that the coverage work (see `coverage_80_plan.md`) turned up in
`smaug_public`. For each one this file records the symptom, the root cause,
the chosen fix and the test changes. Fixes land in `smaug_public` only and
reach the internal `smaug` repo (`yellow/main`) through the normal merge.

All line numbers refer to `smaug_ci` at `9ff8164`, plus the uncommitted CI
timing-test fix.

Fixes are listed in priority order. Each can be a separate commit.

---

## Bug 1: post-processing a failed job hangs forever

**Symptom.** `AsyncSimAgent.wait_for_jobs` never returns for a job that ended
in a specific failure status (`SIMULATION_FAIL`, `METRIC_FAIL`, `SETUP_FAIL` or
`SUBMIT_FAIL`). The only way out is its `timeout`. `postprocess_job` calls it
with no timeout (`async_simagent.py:946-950`), so post-processing a failed job
blocks forever instead of raising its `ValueError("... did not complete
successfully: ...")`.

**Root cause.** `wait_for_jobs` checks a hard-coded list instead of the shared
helper (`async_simagent.py:1219-1225`):

```python
if job_info.status not in [JobStatus.COMPLETED, JobStatus.FAILED,
                           JobStatus.CANCELLED]:
```

The history, from the internal repo, all on 2026-08-06 (-0600):

| Time | Commit | Change |
|---|---|---|
| 15:09 | `8f4cab3` | Added `FAILURE_STATUSES`, `TERMINAL_STATUSES` and `is_terminal()`, and replaced four terminal-state lists. `wait_for_jobs` was missed. That was harmless at the time, because the status tool's `FAILED` was still stored as `FAILED`. |
| 15:11 | `176d405` | Added `SETUP_FAIL` and `SUBMIT_FAIL`. |
| 15:13 | `fb67714` | Mapped the status tool's `FAILED` to `SIMULATION_FAIL` (`async_simagent.py:902-905`). From then on, a live run never stores a plain `FAILED`, so the `FAILED` entry in `wait_for_jobs` can never match. |

`fb67714` itself is correct. The specific cause is used downstream:
- `_collect_completions` copies it into trial records
  (`async_simoptagent.py:2836-2840`);
- `bo_health` diagnostic F reads it (`bo_health.py:739-745`).

So the fix updates `wait_for_jobs`. It does not revert `fb67714`.

**Fix.**

```python
# async_simagent.py, wait_for_jobs
if not job_info.status.is_terminal():
    all_complete = False
```

### Knock-on analysis: no regressions expected

- **In-repo callers never reach the changed branch.** Both callers of
  `postprocess_job` invoke it only after they see `COMPLETED`:
  - the job monitor (`async_simagent.py:1080-1083`);
  - `AsyncSimOptAgent._collect_completions` (`async_simoptagent.py:2765`).

  So foreground, backend and resume runs behave the same.
- **Failure statuses are already final everywhere else.** These all use
  `is_terminal()`, and no code moves a job out of a failure status:
  - `check_job_status` (`:875`, which never re-queries a terminal job);
  - the monitor (`:1073`);
  - `cancel_job` (`:1327`);
  - `_collect_completions` (`:2760`).
- **Cancellation and backend walltime are unchanged.**
  - A user stop and a SIGUSR1 walltime shutdown both mark jobs `CANCELLED`,
    which is terminal before and after the fix.
  - On resume, `_resubmit_cancelled_trial` gives a walltime-cancelled trial
    a *new* job id, and the old one stays `CANCELLED`.
  - An optimistic local `CANCELLED` is never overwritten by a later scheduler
    `FAILED`, because `check_job_status` returns early (`:875`).
- **No reload race.** The registry is read from disk only when an agent is
  created (`:314`) or a registry path is set (`:474`), never while a wait is
  in progress.
- **Unchanged statuses.** `PENDING`, `RUNNING` and `UNKNOWN` behave as before.
- **The only behavior change** is for direct API callers:
  - `wait_for_jobs` now returns promptly for failed jobs;
  - `postprocess_job` on a failed job now raises its existing `ValueError`
    instead of hanging.

  That is the behavior the code was written for.

**Tests.**
- `tests/test_async_simagent_paths.py::test_wait_for_jobs_returns_promptly_for_simulation_failure`
  - Remove the strict `xfail`.
  - Replace the wall-clock check (`< 0.3 s`) with a behavioral one: call
    `wait_for_jobs(["j1"])` with **no** timeout inside
    `asyncio.wait_for(..., timeout=10)`, and assert that it returns
    `{"j1": JobStatus.SIMULATION_FAIL}`.

    With the bug present, the outer timeout fires instead. The point is to
    avoid another wall-clock assertion like the one that made CI flaky.
- Add a test: `postprocess_job` on a `SIMULATION_FAIL` job raises
  `ValueError` mentioning `SIMULATION_FAIL`, again bounded by
  `asyncio.wait_for`.
- Add a parametrized test: `wait_for_jobs` returns for every status in
  `TERMINAL_STATUSES`, and times out for `PENDING` and `RUNNING`.

---

## Bug 2: the shipped example submit config does not load

**Symptom.** `smaug submit-backend ... --submit-config
examples/toy_cli/submit_opt_branin.yaml` fails with `'module_loads' must be a
list`.

**Root cause.** In `examples/toy_cli/submit_opt_branin.yaml:23`, the key
`module_loads:` is followed only by commented-out entries, so YAML reads it
as `null`. `load_submit_config` (`sbatch_generator.py:84-85`) accepts only a
list. Other optional mapping or list keys a user might leave empty the same
way include `env_vars` (`:86-87`).

**Fix (decided): both parts.**
1. Make the loader tolerant. After merging the defaults
   (`sbatch_generator.py`, around `:60-80`), treat an explicit `null` as the
   empty default for `module_loads` (to `[]`) and `env_vars` (to `{}`). A
   key left empty in YAML then means "none", which is what users expect.
2. In the example, write `module_loads: []` and keep the commented items
   below it as guidance, so the shipped file is valid even with older
   loaders.

Doing both means the example is valid on its own, and users who leave either
key empty in their own configs no longer hit the error.

**Tests.**
- `tests/test_cli_backend_paths.py::test_submit_config_yaml_roundtrip_matches_example`:
  remove the strict `xfail`.
- Add tests that `module_loads: null` and `env_vars: null` load as `[]` and
  `{}`, while wrong types (for example a string) are still rejected.

---

## Bug 3: smaller issues

### 3a. A missing `setup_tool_name` is not detected

**Where.** `optimize_runner.py:507-508` (`main`), `:929-930`
(`resume_main`) and `cli.py:98-99` (`cmd_submit_backend`).

**Root cause.** `str(rs.get("setup_tool_name"))` turns a missing key into the
string `"None"`, which is truthy, so `if not setup_tool_name:` never fires.
The run then fails later with a less helpful "setup tool not registered"
error and a different exit code.

**Fix.** Read the raw value and validate it before converting:

```python
raw = rs.get("setup_tool_name")
if not isinstance(raw, str) or not raw.strip():
    print("Error: run spec missing 'setup_tool_name'", file=sys.stderr)
    return 2
setup_tool_name = raw.strip()
```

This applies at all three sites. A small shared helper is an option, but
keeping the change local matches the surrounding code.

**Tests.** Parametrize the existing missing-`setup_tool_name` tests over
three cases: key absent, `None`, and `""`. Each must return 2 with the
"missing 'setup_tool_name'" message, for `main`, `resume_main` and
`submit-backend`. The current tests only use `""`.

### 3b. A YAML-format `stop.flag` cancels jobs but also logs a read error

**Where.** `optimize_runner.py:696-738` (the stop request) and `:741-766`
(the exit path). The same pattern repeats in `resume_main` at about
`:1037-1107`.

**Root cause.** The stop flag is parsed twice. The first read tries JSON and
falls back to YAML; the second read, on exit, is JSON-only. A YAML flag (or
an empty legacy flag) therefore logs `error_reading_stop_flag` even though it
was handled correctly.

There are two related defects in the second read:
- It calls `payload.get(...)` before its `isinstance(payload, dict)` check,
  so a JSON list raises.
- When `cancel_jobs` is true, it calls `cancel_all_jobs` a **second** time
  (the first call is at `:728-731`). That is harmless, because `cancel_job`
  returns early for terminal jobs, but it adds redundant events.

**Fix.**
- Factor a single `_read_stop_flag(path) -> tuple[bool, str]` helper. It tries
  JSON, falls back to YAML, accepts only a mapping, and defaults to
  `(False, "user")`.
- Use the helper once per stop. Record that the stop path already handled
  cancellation (for example in a local `cancel_handled` flag), so the exit
  path neither re-reads the flag nor cancels twice. The exit path still
  handles a flag that appears in the same tick the run finishes.
- Apply the same change in `resume_main`.

**Tests.** Update `test_optimize_runner_paths.py`:
- The YAML-flag case must no longer expect `error_reading_stop_flag`.
- A JSON-list flag is treated as "no directive" without an error event.
- `cancel_all_jobs` runs exactly once per stop. Check this with a
  monkeypatched counter.

### 3c. `status.json` loses `stopped` and `cancelled_jobs` after a stop

**Where.** `optimize_runner.py:734-738`, which writes
`status["stopped"] = True` and `status["cancelled_jobs"] = ...`. The final
write at `:768+` then rebuilds `status` from `opt_agent.status_dict(run)`,
which drops both keys. `resume_main` has the same pattern.

**Fix.** Keep the stop details in local variables and add them to the final
write as well (`stopped`, `cancelled_jobs` and also `cancel_reason`), so
`smaug status` and the analysis skills can see that a run was stopped rather
than completed.

**Tests.** Extend the backend stop-flag tests to assert that `status.json`
ends with `stopped: true`, `cancelled_jobs` set to the directive, and
`finished_at` present.

### 3d. `AsyncSimAgent` log handlers pile up

**Where.** `async_simagent.py:317-323`. Each `AsyncSimAgent()` adds a new
`StreamHandler`, bound to the `sys.stderr` of that moment, to the shared
`"AsyncSimAgent"` logger, and never removes it. `AsyncSimOptAgent` only calls
`getLogger` and is not affected; my earlier bug list wrongly said "each
agent".

**Impact.**
- **Production:** a production orchestrator creates one agent per process,
  so there is no impact.
- **Many agents in one process** (notebooks, scripts, the test suite): every
  log line is printed once per agent ever created.
- **Under pytest:** old handlers point at closed capture streams, which caused
  the "I/O operation on closed file" noise. `tests/conftest.py`
  (`contain_background_activity`) currently works around this.

**Fix (decided): add the guard.** Attach the handler only once. Add it only if the logger has no
handler of its own yet. Mark it, for example with a `_smaug_handler`
attribute, so the check can't be fooled by a handler the user added, and
leave everything else to the application's logging configuration:

```python
self.logger = logging.getLogger("AsyncSimAgent")
if not any(getattr(h, "_smaug_handler", False) for h in self.logger.handlers):
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(...))
    handler._smaug_handler = True
    self.logger.addHandler(handler)
self.logger.setLevel(logging.INFO)
```

Not chosen: attaching no handler at all and leaving configuration to the CLI
and runner entry points. That would change what users see in existing scripts
and needs a broader decision about logging.

**Tests.**
- Constructing three agents leaves exactly one SMAUG handler on the logger.
- A record logged afterwards is emitted once.
- The conftest workaround can stay as defense in depth.

---

## Steps (in order)

1. Bug 1: source fix, the reworked xfail test and the new tests.
2. Bug 2: loader and example, plus tests.
3. Bug 3a: the three validation sites, plus tests.
4. Bugs 3b and 3c together, since they touch the same stop-flag code in
   `main` and `resume_main`, plus tests.
5. Bug 3d: logger handler guard, plus tests.

## Verification

After each step:
- `pytest` (the CI command, with coverage) passes, run at least twice. No
  `xfail` remains for a fixed bug. A strict xfail that starts passing fails
  the suite, which is what forces its removal.
- `ruff check`, `ruff check --preview` and `ruff format --check` pass.
- Coverage stays at or above its current 95%.

For bug 2, also run `smaug submit-backend` against the example with a fake
`sbatch` (as the tests do), to confirm the example loads end to end. Real
SLURM submission is not tested.

## Decisions (resolved 2026-12-18)

- **Bug 2:** fix both the loader (accept `null` for `module_loads` and
  `env_vars`) and the example (`module_loads: []`).
- **Bug 3d:** add the handler guard.
