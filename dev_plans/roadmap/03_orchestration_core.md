# Stage 3: streamlined orchestration core

> **Work package A1** (track A, can start now). Owns contract K1. See `00_overview.md`,
> "Parallel tracks".

## Goal

Replace today's mix of event loops and threads with **one event loop that owns
all run state**. Make the job lifecycle an explicit state machine, and back the
whole thing with a suite of fault-injection tests. This removes the class of
bugs found in December 2026, instead of patching each one, and gives stages 4
(scheduler backends) and 6 (the Ax engine) a clean core to plug into.

## Why (the current architecture, verified in the code)

Today one run involves several threads and event loops:

| Where | What runs there |
|---|---|
| Runner main thread (`optimize_runner.py:852-887`, `:1142-1177`) | A `while True` loop with `time.sleep`: writes `status.json`, polls `stop.flag`, runs signal handlers, and cancels jobs through a **separate** `asyncio.run(...)` (`:218`) |
| Background thread (`start_run`/`resume_run` in `async_simoptagent.py`) | Its own event loop, running `_orchestrate_run` |
| `resume_main` (`:1109`) | `resume_run` inside yet another `asyncio.run`. Resubmissions start the job monitor on *that* loop, which then shuts down (Bug 5). |
| The orchestration loop itself | The GP fit and acquisition optimization run inline (`_fit_model` at `:2540`, `_propose_one` at `:2566`), blocking job polling while they run |
| The orchestration loop itself | Status, postprocess and cancel tool calls run inline (`async_simagent.py:918`, `:1032`, `:1463`). Only setup and submit go to worker threads. |

Shared mutable state, the job maps and `TrialRecord`s, is touched from two
threads. That needed the stopgap `threading.RLock` from Bug 7. Trials are
registered *after* their jobs are submitted, which caused Bug 6. Stop flags
were never cleaned up (Bug 4).

## Scope

In scope:
- A new core package.
- A job and trial state machine.
- One stop path.
- Atomic persistence.
- An `OptimizerPolicy` boundary.
- A fault-injection harness.
- Moving the runner and CLI onto the new core.

Out of scope:
- Scheduler backends (stage 4).
- Replacing the BO engine (stage 6). The current BoTorch code moves behind the
  new policy boundary unchanged.

Not changed: CLI commands, the run directory layout, file schemas (with a
version field added where one is missing), and the toolpack and run-spec
formats.

## Design

### Ownership rule

One `asyncio` loop, on the process's main thread, owns **all** mutable run
state. Other threads only run *pure* or *blocking* work, and they get
immutable inputs. Their results come back to the loop, which applies them.
With this rule there are no shared-state locks.

- **Tool calls:** every tool call (setup, submit, status, postprocess, cancel)
  goes through `asyncio.to_thread`, bounded by one semaphore sized from
  `max_concurrent_jobs` (with a separate small pool for status polls). The
  result is applied on the loop.
- **BO proposals:** the loop builds a `CampaignSnapshot` (frozen data: trial
  parameters, metrics, statuses, pending points, config). It then runs
  `policy.propose(snapshot, n)` in a worker thread and applies the returned
  candidates on the loop. A slow GP fit no longer stalls job polling.
- **Signals:** signals use `loop.add_signal_handler`, which only sets a stop
  request. The handler itself does no file or job work.
- **The status writer, stop-flag watcher and job poller** are plain tasks on
  the same loop.

### Package layout (`src/smaug/core/`)

| Module | Contents |
|---|---|
| `campaign.py` | `Campaign`: start, resume, the run loop, and one `request_stop(reason, cancel_jobs)` path used by the stop flag, signals, the CLI and `KeyboardInterrupt` |
| `jobs.py` | `JobRecord` and the **state machine**, plus `JobManager` (submit, poll, cancel, all through the tool adapter from stage 2) |
| `trials.py` | `TrialRecord` and the links between trials and jobs |
| `persistence.py` | Atomic JSON writes (write to a temporary file, `fsync`, then `os.replace`), the append-only `events.log`, schema versions, and readers for every run-directory file |
| `stopping.py` | Reading and consuming the stop flag (the Bug 4 behavior), and recording stop details |
| `policy.py` | The `OptimizerPolicy` protocol, and `BoTorchPolicy`: today's `_SpaceCodec`, `_build_train_data`, `_fit_model` and `_propose_one` logic moved over unchanged |

`AsyncSimAgent` and `AsyncSimOptAgent` become thin, deprecated facades over the
core for one release, or are kept as programmatic APIs (**OQ-03.1**).

### Job state machine

```text
SUBMITTING -> PENDING -> RUNNING -> COMPLETED -> (metric recorded) | METRIC_FAIL
SUBMITTING -> SETUP_FAIL | SUBMIT_FAIL
PENDING|RUNNING -> SIMULATION_FAIL
any non-terminal -> CANCEL_REQUESTED -> CANCELLED
```

- One `transition(job, new_state, **facts)` function enforces this table.
  Terminal states can't be left. `CANCEL_REQUESTED` absorbs late poll results
  (cancel wins, as in Bug 7) and records what the scheduler finally reported,
  for the record.
- **The trial is created before its job is submitted** (`SUBMITTING`), and its
  `job_id` is filled in on success. A stop can then always see every job
  launched or being launched, which fixes Bug 6 by design.
- The persisted statuses keep today's values (`PENDING`, `COMPLETED`,
  `SIMULATION_FAIL`, and so on) so the analysis skills keep working.
  `SUBMITTING` and `CANCEL_REQUESTED` are transient and are written as the
  nearest existing value, or added to the schema documentation, whichever is
  decided in review.

### The `OptimizerPolicy` boundary

```python
class OptimizerPolicy(Protocol):
    def initial_design(self, snapshot: CampaignSnapshot, n: int) -> list[Params]: ...
    def propose(self, snapshot: CampaignSnapshot, n: int) -> Proposal: ...
    def diagnostics(self) -> dict[str, object] | None: ...   # last fit, plain data
```

The policy is **stateless from the run's point of view**: everything it needs
is in the snapshot, which is built from SMAUG's own records (P1). This is the
boundary stage 6 implements with Ax.

### Fault-injection harness (`tests/harness/`)

- **A scripted fake scheduler** that implements the tool contract: jobs whose
  state changes on command or on schedule, deterministic "kill", "hang",
  "fail at stage X", and hooks that pause inside any tool call. It uses gates,
  as in the Bug 7 tests, instead of sleeps.
- **A scenario catalogue,** each scenario a parametrized test against the
  `Campaign`:
  1. a stop between submit and trial registration (Bug 6);
  2. a cancel during a status poll (Bug 7);
  3. a walltime signal with a full pool, then resume (Bugs 4 and 5);
  4. a leftover `stop.flag`, then resume (Bug 4);
  5. `smaug stop` while the resume job is still queued (the flag must be honored);
  6. the orchestrator killed with SIGKILL mid-tick, then resume from the files;
  7. a registry write that fails, then the next write succeeds;
  8. postprocess failing while a cancel is in progress;
  9. duplicate or late status reports for a terminal job;
  10. the GP fit raising (the run keeps going on Sobol or stops cleanly, by policy).
- **Checks after every scenario:** every launched job ends in a terminal state
  with a reason; trials and jobs are consistent; the files on disk parse and
  agree; no threads or processes are left behind.
- Run in CI on 2-CPU Linux (the current runners), and locally in the colima
  container described in the project memory.

## Files to change

- New: `src/smaug/core/*`, `tests/harness/*`, `tests/test_core_*.py`.
- Moved, logic unchanged: the BO internals from `agents/async_simoptagent.py`
  into `core/policy.py`.
- Simplified: `orchestrator/optimize_runner.py` (argument parsing, config
  loading, and a call to `Campaign`), and `cli.py`, which stays the same from
  the outside.
- Deprecated or thinned: `agents/async_simagent.py` and
  `agents/async_simoptagent.py`.
- Docs: `docs/architecture.md` (rewritten), `AGENTS.md` (its architecture
  section).

## Steps

0. **Publish contract K1 first,** as its own small PR: `core/policy_api.py`
   with the `OptimizerPolicy` protocol and the `CampaignSnapshot` dataclasses
   (types and docstrings only, no behavior), reviewed by track B. Track B builds
   against it from then on. Also note that track B's feasibility call site
   (B2) in `_propose_one` must move with the BO code in step 4.
1. **Harness first, on the current code.** Write the scenario catalogue
   against today's runner, and confirm the Bug 4-7 fixes. This fixes the
   expected behavior before the refactor.
2. **`persistence.py`.** Atomic writes and readers, with golden-file tests that
   pin today's on-disk format.
3. **`jobs.py` and `trials.py`.** The state machine, with exhaustive
   transition tests.
4. **`policy.py`.** Extract `BoTorchPolicy` and prove it gives the same
   numbers as today: with the same seed and data, the same candidates within
   tolerance.
5. **`campaign.py`.** The single-loop run, start and resume, and the stop path.
6. **Switch the runner and the CLI to `Campaign`.** Run the harness, the full
   suite and the e2e tests, all on 2-CPU Linux.
7. **Remove the old thread and loop code,** including the Bug 7 lock, and
   either keep the facades or make them deprecations.

## Verification

- Every harness scenario passes, 20 times in a row, on 2-CPU Linux (gate G2).
- The golden-file tests show the run-directory files are unchanged or
  versioned.
- The toy campaign produces the same candidate sequence as today with a fixed
  seed.
- A run directory created by 0.2 resumes on the new core.

## Risks

- **Size of the refactor.** Mitigated by making the harness and golden files
  the first steps, and by moving the BO code unchanged.
- **Programmatic users of `AsyncSimOptAgent`.** Mitigated by facades and a
  deprecation period.
- **`add_signal_handler` only works on the main thread on Unix.** The runner
  is always on the main thread; Windows is not a target.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-03.1 [OPEN]** Should `AsyncSimAgent` and `AsyncSimOptAgent` stay as supported
  Python APIs (facades over the core), or be deprecated in favor of `Campaign`?
  - *Recommendation:* Keep them as facades for one release, then decide from user
    feedback.
  - *Decision:* _(unanswered)_
- **OQ-03.2 [OPEN]** Should `SUBMITTING` and `CANCEL_REQUESTED` be persisted as new
  status values (which needs a schema and skills update), or mapped to existing ones?
  - *Recommendation:* Map them to existing values in 0.3, and reconsider for 1.0.
  - *Decision:* _(unanswered)_
- **OQ-03.3 [OPEN]** When the GP fit fails, should the run fall back to Sobol for that
  tick, or stop with an error? Today the run's error is set.
  - *Recommendation:* Fall back to Sobol for that tick, log a warning, and stop after N
    failures in a row.
  - *Decision:* _(unanswered)_

## Exit criteria

- Gate G2 passes.
- No mutable run state is shared across threads.
- The suite, the e2e tests and the harness are green on 2-CPU Linux.
- `docs/architecture.md` describes the new core.
