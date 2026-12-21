# Stage 4: scheduler backends and Flux support

> **Work package A2** (track A, after A1). Owns contract K6 (`SchedulerBackend`), which
> `smaug doctor` (stage 10) consumes. See `00_overview.md`, "Parallel tracks".

## Goal

Put every scheduler-specific behavior behind one `SchedulerBackend` interface.
Move SLURM behind it with no change in behavior, and add a **Flux** backend, so
the orchestrator can run as a Flux batch job (with the same walltime/resume
behavior) on Flux-managed systems, and inside Flux instances started within
SLURM allocations.

## What "scheduler support" means in SMAUG

**Simulation jobs are submitted by the user's tools**, so SMAUG doesn't own how
they are scheduled. SMAUG's own scheduler-specific behavior is limited to:

1. **Submitting the orchestrator as a batch job** (`submit-backend` and
   `resume-backend`): generating the script, submitting it, and parsing the job
   id.
2. **Walltime warning signals:** asking the scheduler to send the orchestrator
   a signal (today `SIGUSR1@60`) before its walltime ends.
3. **The fallback cancel** when a toolpack has no cancel tool (today `scancel`).
4. **Scrubbing the bridge environment:** stripping scheduler variables (today
   `SLURM_*` and `SRUN_*`) so a worker launched through the bridge doesn't
   inherit the orchestrator's job context.
5. **Reference toolsets and docs** for submitting simulations under that
   scheduler.

## Current SLURM coupling (verified in the code)

- `orchestrator/sbatch_generator.py`: the `#SBATCH` directives (`:156-186`) and
  the default signal `SIGUSR1@60` (`:57`, `:189`).
- `cli.py` (`submit-backend`, `resume-backend`): runs `sbatch` through
  `subprocess.run`, and parses "Submitted batch job N".
- `agents/async_simagent.py`: `_scancel_fallback`, guarded by
  `shutil.which("scancel")`.
- `tools/bridge.py:66`: `_SLURM_ENV_PREFIXES = ("SLURM_", "SRUN_")`.
- `toolpack.py:58`: the `slurm_orchestrator` mapping.
- The `smaug-submit-opt-setup` skill and its docs.

## Design

### The interface (`src/smaug/schedulers/`)

```python
class SchedulerBackend(Protocol):
    name: str                                  # "slurm" | "flux" | "local"
    def render_batch_script(self, cfg: SubmitConfig, command: list[str],
                            run_dir: str) -> str: ...
    def submit_batch(self, script_path: str) -> str: ...      # returns a job id
    def cancel(self, job_id: str) -> bool: ...                # fallback cancel
    env_prefixes_to_scrub: tuple[str, ...]
    def detect(env: Mapping[str, str]) -> bool: ...  # SLURM_JOB_ID, FLUX_URI
```

Implementations:
- **`slurm.py`:** today's code moved over. Golden-file tests pin the generated
  script byte for byte.
- **`flux.py`:** new; see below.
- **`local.py`:** runs the orchestrator as a detached local process. This is
  for laptops and CI, and for testing backend mode without a scheduler.

### Configuration

- **`submit_opt.yaml`** gains `scheduler: slurm | flux | local`, defaulting to
  `slurm` for backward compatibility. The common keys (`time`, `nodes`,
  `ntasks_per_node`, `cpus_per_task`, `job_name`, `signal`, `env_vars`,
  `module_loads`, `conda_env`) map onto each backend. Scheduler-only options go
  in a per-backend block: the existing `account`, `reservation`, `qos` and
  `constraint` for SLURM, and a `flux:` block with queue, bank and so on.
- **An option the selected backend can't express is an error, not silently
  dropped.**
- **The toolpack's `slurm_orchestrator`** keeps working as an alias.
  `orchestrator_backend:` becomes the general name.
- **The fallback cancel and the bridge scrubbing** use the backend found by
  `detect()`, or the one configured.

### The Flux backend

Checked against the flux-core manual pages on 2026-12-20 (`doc/man1`, `doc/man7`
on master; latest tag v0.92.0). Step 1 still confirms them on a running
instance.

- **Batch script:** submission directives are lines starting with a sentinel
  such as `# flux:` (RFC 36). All directives in a file must use the same
  sentinel and be grouped together **(verified 2026-12-20, `flux-batch(1)`)**.
  The exact resource flag names (`-N`, `-n`, cores per task, time limit, job
  name) are confirmed on a live instance in step 1. `flux batch` prints the
  job id on standard output on success **(verified 2026-12-20)**.
- **Walltime signal:** `--signal=SIG@TIME` sends `SIG` to the job `TIME`
  before its time limit. `TIME` uses Flux Standard Duration (`30` is 30 s,
  `1h` is one hour), and the defaults are **SIGUSR1 and 60 s**, the same as
  SMAUG's SLURM default `SIGUSR1@60`. If `TIME` exceeds the job's remaining
  time when it starts, the signal is sent immediately **(verified 2026-12-20,
  `job-other-options.rst`)**. So the in-script timer fallback is not needed.
- **Job ids:** Flux prints job ids in its F58 encoding, which uses a non-ASCII
  first character (`ƒ`). To keep P1 (plain ASCII files), **store job ids as
  decimal**, read with `flux jobs -no {id.dec} <id>`. Alternatively, set
  `FLUX_F58_FORCE_ASCII` so the ASCII `f` is printed (the `id.f58plain`
  field is the same). Accept either form on input **(verified 2026-12-20,
  `flux-jobs(1)`, `flux-environment(7)`)**. Correction: an earlier draft
  cited `flux job id --to=dec`; no such conversion is documented.
- **Fallback cancel:** `flux cancel <id>`.
- **Bridge scrubbing:** `FLUX_*` prefixes (keeping whatever is needed to reach
  a *different* instance; this needs review).
- **Reference toolset** (`src/smaug/tools/flux/`): plain-function (stage 2)
  setup, submit, status and cancel tools for running simulations under Flux.
  Submit uses `flux submit`/`flux batch`, status uses
  `flux jobs -no {status} <id>`, and cancel uses `flux cancel <id>`
  **(verified 2026-12-20, `flux-jobs(1)`, `flux-cancel(1)`)**. The `status` field
  maps onto SMAUG's job statuses:

  | Flux `status` | SMAUG status |
  |---|---|
  | `DEPEND`, `SCHED` | `PENDING` |
  | `RUN`, `CLEANUP` | `RUNNING` |
  | `COMPLETED` | `COMPLETED` |
  | `FAILED`, `TIMEOUT` | `FAILED` (recorded as `SIMULATION_FAIL`) |
  | `CANCELED` | `CANCELLED` |

   A matching `tools/slurm/` reference toolset gives the two
  backends the same shape.
- **Implementation:** the CLI through `subprocess` first, with no new
  dependency. The Flux Python bindings (`flux.job`) can be added later behind
  an optional extra.

## Files to change

- New: `src/smaug/schedulers/{__init__,base,slurm,flux,local}.py`,
  `src/smaug/tools/{slurm,flux}/`, and `examples/flux_cli/`.
- Changed: `cli.py` (backend selection and submission); `sbatch_generator.py`
  (becomes a shim over `schedulers.slurm`, then is removed after
  deprecation); `toolpack.py` (the alias); `tools/bridge.py` (scrubbing driven
  by the backend); and the core's fallback cancel (stage 3).
- Docs: `docs/backends.md` (new), `docs/cli.md`, `docs/installation.md`, and
  the skills `smaug-submit-opt-setup` and `smaug-job-submission`.

## Steps

1. **Confirm the Flux facts on a live instance.** Run the `fluxrm/flux-sched`
   container in colima. The image exists on Docker Hub, with tags `latest`,
   `el9`, `el10` and `alpine` **(verified 2026-12-20)**. Use `flux start` to bring up a
   single-node instance, then confirm the `flux batch` directives, `--signal`,
   job-id formats, the `flux jobs` output and `flux cancel`. Record the
   flux-core version tested.
2. **The interface, with SLURM moved behind it.** Golden-file tests for the
   sbatch scripts; the suite passes unchanged.
3. **The local backend.** It lets backend-mode e2e tests run in CI without a
   scheduler.
4. **The Flux backend.** Unit tests with fake `flux` executables, as with
   today's fake `sbatch`.
5. **The Flux reference toolset and example.**
6. **An integration job in CI** that runs the toy Branin campaign inside the
   Flux container: submit-backend, a walltime signal, then resume-backend.
   This can be an optional or scheduled workflow if it's slow.
7. **Docs and skills.**

## Verification

- The SLURM scripts are byte-identical to today's (golden tests).
- A Flux end-to-end run in the container: the orchestrator runs as a Flux
  job, receives the walltime signal, stops cleanly, resumes, resubmits the
  walltime-cancelled trials, and reaches its budget.
- The local backend runs the same e2e scenario in regular CI.
- Every job id written to the run directory is ASCII.

## Risks

- **Differences between Flux versions** (flags, output formats). Mitigated by
  step 1, by recording the version, and by parsing defensively.
- **The many scheduler options.** Mitigated by mapping only the common keys
  and passing everything else through per-backend blocks with validation.
- **Nested Flux-in-SLURM environments,** where both sets of variables are
  present. `detect()` order and an explicit `scheduler:` setting resolve
  which one applies.

## Open questions for the project owner

Status key: **OPEN** means the question is waiting on the project owner. When
it's answered, change **OPEN** to **DECIDED YYYY-MM-DD**, fill in the
decision, and update the index in `00_overview.md`.

- **OQ-04.1 [OPEN]** Which Flux systems and versions should SMAUG target first (for
  example El Capitan-class systems, or Flux inside SLURM allocations at LANL)?
  - *Decision:* _(unanswered)_
- **OQ-04.2 [OPEN]** Should a PBS Pro backend be planned now (same interface) or left for
  later?
  - *Recommendation:* Later, when there's a concrete user.
  - *Decision:* _(unanswered)_

## Exit criteria

- `scheduler: flux` works end to end in the container, including walltime and
  resume.
- SLURM behavior is unchanged.
- Docs and skills cover both schedulers.
