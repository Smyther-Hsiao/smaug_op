---
name: smaug-job-submission
description: Use when a SMAUG user wants to submit an optimization run after they've generated their toolpack, run-spec, and (optionally) submit_opt YAML files. Helps setup workspace and execute the appropriate smaug CLI command.
---

# SMAUG Job Submission

## Overview

Interview a SMAUG user and submit their optimization run using the appropriate
CLI command (`smaug submit` for frontend or `smaug submit-backend` for
backend). The user already has the required YAML files (toolpack, run-spec, and
optionally submit_opt for backend). This skill does NOT generate YAML files
(use `smaug-optimization-setup` for that).

**Key responsibilities:**
1. Validate Python environment has SMAUG installed
2. Ensure workspace directory exists (create if needed, with symlink guidance)
3. Execute the appropriate submission command based on user preferences

**Important:** The SMAUG CLI expects the workspace to be relative to the **current working directory** where the submission command is executed. Therefore, the proper submission order is to `cd` into the directory containing the YAML files (toolpack, run-spec, and optionally submit_opt) and then execute the smaug CLI command. All YAML files should exist in the same directory as where the workspace directory exists (or was created).

## Core Workflow

The skill follows a linear interview with six phases:
- Phase -1: Python environment validation
- Phase 0: Toolpack discovery and workspace extraction
- Phase 1: Workspace setup (create directory or symlink if needed)
- Phase 2: Submission mode selection (frontend vs backend)
- Phase 2a: Frontend mode details (keep session open vs close with nohup)
- Phase 3: Run-spec collection
- Phase 4: Backend config collection (conditional)
- Phase 5: Command execution and monitoring guidance

## Checklist

Create one todo per phase:
- [ ] Phase -1 — Python environment
- [ ] Phase 0 — Toolpack discovery
- [ ] Phase 1 — Workspace setup
- [ ] Phase 2 — Submission mode selection
- [ ] Phase 2a — Frontend mode details (conditional)
- [ ] Phase 3 — Run-spec collection
- [ ] Phase 4 — Backend config (conditional)
- [ ] Phase 5 — Command execution

## Workflow

### Phase -1 — Python environment

- Ask the user for the path to the Python executable where SMAUG is installed.
- **Suggest `./.venv/bin/python`** as the default.
- Validate the Python environment:
  - Check that the Python executable file exists using `ls <python_path>`.
  - Verify SMAUG is installed by running:
    `<python> -c "import smaug; print('SMAUG imported successfully')"`
  - On validation failure, report the exact error and ask for a corrected path.
  - Retry validation with the new path until successful.
- Store the validated Python path for use in Phase 5 command construction.
- **Resolve the Python path to absolute** (use `os.path.abspath()` in Python) so that Phase 5 commands use the absolute path regardless of the current working directory.

**Error handling:**
- Python executable not found: Report attempted path, suggest checking if the
  virtual environment exists or is activated. Ask for correct path.
- SMAUG import fails: Report the full import error message, suggest installing
  SMAUG in the environment (`pip install -e .` from repo root) or providing a
  different Python path. Ask for correct path.

### Phase 0 — Toolpack discovery

- Ask user for the path to the toolpack YAML file.
- **Validate the path:**
  - Check file exists using the Read tool.
  - Check file is within the smaug repository directory (your write sandbox).
    All YAML files must be within this directory tree due to write sandbox
    constraints.
  - On validation failure, report the error and ask for a corrected path.
- Load the toolpack YAML:
  - Use Python to parse with `yaml.safe_load()`:
    `<python> -c "import yaml; print(yaml.safe_load(open('<toolpack_path>'))['workspace'])"`
  - Extract the `workspace` field from the loaded YAML.
  - If loading fails, report the exact error and exit the workflow.
  - If `workspace` field is missing, report that the toolpack must have a
    `workspace` field and exit.
- **Determine the submission directory:** This is the directory containing the
  toolpack YAML file. All YAML files (toolpack, run-spec, and optionally
  submit_opt) should be in this same directory, and the workspace will be
  resolved relative to this directory.
  - Resolve the submission directory to an **absolute path** (use
    `os.path.abspath(os.path.dirname(toolpack_path))` in Python) so that the
    `cd` command in Phase 5 works reliably regardless of the current working
    directory.
- Store the toolpack path, its directory (submission directory as absolute path), and extracted
  workspace value for later phases.

**Error handling:**
- File not found: Report attempted path, ask for correct path.
- File outside repository: Explain that all YAML files must be within the smaug
  repository directory (your write sandbox) due to write sandbox constraints.
  Ask user to move the file or provide a path within the repository.
- YAML parse error: Report the parse error, suggest checking YAML syntax, exit.
- Missing workspace field: Explain that toolpack must contain a `workspace`
  field, exit.

### Phase 1 — Workspace setup

- **Resolve workspace path:** The workspace field in the toolpack is relative
  (e.g., `./async_opt_branin`). Resolve it as relative to the **submission
  directory** (the directory containing the toolpack YAML file, which should
  also contain the run-spec and optionally submit_opt YAML files).
  - If toolpack is at `/path/to/hoard/my.toolpack.yaml` and workspace is
    `./my_workspace`, the resolved path is `/path/to/hoard/my_workspace`.
- **Check if workspace exists:** Use the Read tool to check if the resolved
  workspace path exists.
- **If workspace exists:**
  - Inform user: "Workspace directory exists at `<resolved_path>`"
  - Proceed to Phase 2
- **If workspace does not exist:**
  - Explain: "The workspace directory must exist before submitting the
    optimization run. The workspace will contain all run directories, job
    outputs, and state files."
  - Explain best practice: "Best practice is to create the workspace as a
    symlink pointing to a location on a scratch filesystem (like
    `<scratch_dir>/<workspace_name>`) designed for large storage.
    This avoids filling up your home directory with potentially large simulation
    outputs."
  - Remind: "Due to write sandbox constraints, directories and symlinks can only
    be created within the smaug repository directory (your write sandbox)."
  - Offer two options:
    - **A) Create as regular directory** at the resolved path
    - **B) Create as symlink** pointing to a user-specified target path
  - **If user chooses directory (A):**
    - Use bash to create: `mkdir -p <resolved_path>`
    - Verify creation: Check the path exists after creation
    - On error: Report the error (likely permissions), suggest resolution
  - **If user chooses symlink (B):**
    - Ask for target path (e.g., `<scratch_dir>/my_workspace`)
    - Validate target directory exists: Use bash `ls -d <target_path>`
    - If target doesn't exist:
      - Explain: "The symlink target must exist before creating the symlink."
      - If target is within allowed paths, offer to create it with `mkdir -p`
      - If target is outside allowed paths or user declines, ask them to create
        it manually first and re-run this workflow
      - Exit if target cannot be created
    - Create symlink: `ln -s <target_path> <resolved_path>`
    - Verify creation: Check the symlink exists with `ls -la <resolved_path>`
    - On error: Report the error, suggest resolution
  - Verify workspace is accessible before proceeding to Phase 2

**Error handling:**
- Target exists as file: Report that the workspace path exists as a file (not a
  directory), cannot create directory/symlink. Ask user to remove the file or
  choose a different workspace name.
- Permission errors: Report the permission error, suggest checking filesystem
  permissions or contacting system administrator.
- Symlink target doesn't exist and can't be created: Ask user to manually create
  the target directory and re-run the workflow.

### Phase 2 — Submission mode selection

- Ask user: "Do you want to submit on the Frontend (login node) or Backend
  (SLURM)?"
- Explain the tradeoffs:
  - **Frontend:** Best when the optimization needs to run longer than backend
    walltime limits (typically >12 hours on HPC systems). The orchestrator runs
    directly on the login node. Requires keeping the session alive or using
    nohup to detach.
  - **Backend:** Best when walltime limits are sufficient for your optimization
    and/or you want to avoid long-running processes on login nodes. Submits the
    orchestrator as a SLURM batch job with resource allocation and time limits.
- Record the user's choice (frontend or backend) for Phase 5.
- If frontend chosen, proceed to Phase 2a.
- If backend chosen, skip to Phase 3.

### Phase 2a — Frontend mode details (conditional)

**This phase only runs if user chose Frontend in Phase 2.**

- Ask: "Will you keep this OpenCode session open for the entire optimization
  run, or do you want the job to continue running after you close OpenCode?"
- Explain the two options:
  - **A) Keep session open:** Uses background job syntax (`&`). The job runs in
    the background but remains attached to the terminal. **The job will be
    killed if you close OpenCode or this terminal session.** Choose this if you
    plan to keep OpenCode open for the full duration of the optimization.
  - **B) Close OpenCode session:** Uses `nohup` (no hangup) to detach the
    process from the terminal. The job ignores hangup signals and continues
    running independently. **The job persists even after closing OpenCode.**
    Choose this for long-running optimizations where you don't want to keep
    OpenCode open.
- Record the user's choice (keep session open or close session) for Phase 5.

### Phase 3 — Run-spec collection

- Ask user for the path to the run-spec YAML file.
- **Validate the path:**
  - Check file exists using the Read tool.
  - Check file is within the smaug repository directory (your write sandbox).
  - **Verify the run-spec is in the same directory as the toolpack** (the
    submission directory). If not, warn the user that all YAML files should be
    in the same directory for proper submission.
  - On validation failure, report the error and ask for a corrected path.
- Store the run-spec path for Phase 5 command construction.

**Error handling:**
- File not found: Report attempted path, ask for correct path.
- File outside repository: Explain the write sandbox constraint, ask user to
  move the file or provide a path within the repository.
- File not in submission directory: Warn user that run-spec should be in the
  same directory as the toolpack for proper submission. Ask if they want to
  continue anyway or provide a corrected path.

### Phase 4 — Backend config (conditional)

**This phase only runs if user chose Backend in Phase 2.**

- Ask user for the path to the submit_opt YAML file (the SLURM backend
  configuration, typically named like `submit_opt_*.yaml`).
- **Validate the path:**
  - Check file exists using the Read tool.
  - Check file is within the smaug repository directory (your write sandbox).
  - **Verify the submit_opt is in the same directory as the toolpack** (the
    submission directory). If not, warn the user that all YAML files should be
    in the same directory for proper submission.
  - On validation failure, report the error and ask for a corrected path.
- Store the submit_opt path for Phase 5 command construction.

**Error handling:**
- File not found: Report attempted path, ask for correct path.
- File outside repository: Explain the write sandbox constraint, ask user to
  move the file or provide a path within the repository.
- File not in submission directory: Warn user that submit_opt should be in the
  same directory as the toolpack for proper submission. Ask if they want to
  continue anyway or provide a corrected path.

**If user chose Frontend in Phase 2, skip this phase entirely.**

### Phase 5 — Command execution

**Build the command based on user choices from earlier phases.**

#### Command Construction

**Generate timestamp (for frontend modes only):**
- Format: `YYYYMMDD_HHMMSS` (e.g., `20260719_143022`)
- Use Python: `<python> -c "from datetime import datetime; print(datetime.now().strftime('%Y%m%d_%H%M%S'))"`
- Extract the workspace name (basename) from the resolved workspace path for the
  output filename

**Frontend - Keep Session Open:**
```bash
cd <submission_dir> && <python> -m smaug.cli submit --toolpack <toolpack_filename> --run-spec <run_spec_filename> &> <workspace_name>_<TIMESTAMP>.out &
```

**Frontend - Close Session (nohup):**
```bash
cd <submission_dir> && nohup <python> -m smaug.cli submit --toolpack <toolpack_filename> --run-spec <run_spec_filename> &> <workspace_name>_<TIMESTAMP>.out &
```

**Backend:**
```bash
cd <submission_dir> && <python> -m smaug.cli submit-backend --toolpack <toolpack_filename> --run-spec <run_spec_filename> --submit-config <submit_opt_filename>
```

Where:
- `<python>` is the **absolute path** of the validated Python executable from Phase -1 (resolve using `os.path.abspath()` in Python)
- `<submission_dir>` is the **absolute path** to the directory containing the toolpack YAML file (from Phase 0, resolved to absolute path)
- `<toolpack_filename>` is just the filename (basename) of the toolpack YAML
- `<run_spec_filename>` is just the filename (basename) of the run-spec YAML
- `<submit_opt_filename>` is just the filename (basename) of the submit_opt YAML (backend only)
- `<workspace_name>` is the basename of the workspace (e.g., `my_workspace`)
- `<TIMESTAMP>` is the generated timestamp

#### Execution Steps

1. **Build the full command string** based on the user's choices (including the `cd` to submission directory)
2. **Show the command to the user** before execution
3. **Execute the command** using the bash tool
4. **Capture and display output** (both stdout and stderr)
5. **Provide post-execution monitoring guidance** based on mode:

**Frontend mode guidance:**
- Inform user about the output file location: `<workspace_name>_<TIMESTAMP>.out` (created in the submission directory)
- Suggest monitoring: `tail -f <workspace_name>_<TIMESTAMP>.out`
- Explain: "The optimization run is now executing. Monitor progress by watching
  the output file. The orchestrator will create a run directory inside the
  workspace with full state and logs."
- Suggest status checking once run directory appears:
  `<python> -m smaug.cli status --run-dir <workspace>/<run_dir>`
- If "keep session open" mode: Remind user to keep OpenCode open
- If "close session" mode: Inform that they can safely close OpenCode

**Backend mode guidance:**
- Parse the output to extract the SLURM job ID and run directory path
- Display: "Submitted orchestrator as SLURM job <job_id>"
- Display: "Run directory: <run_dir>"
- Suggest monitoring commands (using absolute Python path):
  - Status: `<python> -m smaug.cli status --run-dir <run_dir>`
  - Logs: `<python> -m smaug.cli logs --run-dir <run_dir> --follow`
- Explain: "The orchestrator is running as a SLURM job. Use the commands above
  to monitor progress. Status and logs will be available once the job starts."

**Error handling:**
- Command execution failure: Capture stderr, display full error message to user.
  Suggest checking that YAML files are valid (they can validate manually with
  `<python> -c "from smaug.toolpack import load_toolpack; load_toolpack('<path>')"` using the absolute Python path).
- Process backgrounding issues (frontend): If bash reports failure to background
  the process, display the error and suggest checking system resource limits.

## Error Handling Summary

This section consolidates error handling guidance from all phases.

### Python Environment (Phase -1)
- **Executable not found:** Suggest checking if virtual environment exists, try
  `./.venv/bin/python` or `python3`. Ask for correct path.
- **Import failure:** Display full error from `import smaug` test, suggest `pip install -e .` from repo
  root. Ask for different Python path.

### File Validation (Phases 0, 3, 4)
- **File not found:** Report attempted path, ask for corrected path.
- **File outside repository:** Explain write sandbox constraint (the smaug
  repository directory is your write sandbox), ask to move file or provide path
  within repo.
- **YAML parse error:** Report parse error, suggest checking syntax, exit.

### Workspace Creation (Phase 1)
- **Path exists as file:** Cannot create directory/symlink over a file, ask user
  to remove file or choose different workspace name.
- **Permission denied:** Suggest checking filesystem permissions, contact admin
  if needed.
- **Symlink target doesn't exist:** Offer to create if within allowed paths,
  otherwise ask user to create manually.

### Command Execution (Phase 5)
- **Command failure:** Display stderr, suggest validating YAMLs manually.
- **Backgrounding failure:** Display error, suggest checking system resources.

## Common Mistakes

- **Forgetting to validate Python path first:** Always run Phase -1 validation
  before proceeding. Invalid Python path will cause Phase 5 to fail.
- **Using absolute workspace paths:** The toolpack `workspace` field should be
  relative (e.g., `./my_workspace`). Skill resolves it relative to the
  submission directory (where the toolpack YAML is located).
- **Skipping workspace creation:** The workspace must exist before submission.
  The smaug CLI will not create it automatically.
- **Choosing "keep session open" then closing OpenCode:** Warn users clearly
  that their job will be killed if they close OpenCode with this option.
- **Not creating symlink target first:** If user chooses symlink option, the
  target directory must exist before creating the symlink.
- **YAML files in different directories:** All YAML files (toolpack, run-spec,
  and optionally submit_opt) must be in the same directory (the submission
  directory) for proper submission. The workspace is resolved relative to this
  directory.

## Scope Boundaries

- This skill does NOT generate YAML files. Use `smaug-optimization-setup` for
  that.
- This skill does NOT validate YAML content beyond checking files exist and
  load. Deep validation happens when the CLI executes.
- This skill does NOT monitor job execution. Users should use `smaug status` and
  `smaug logs` commands for monitoring.
- This skill does NOT handle resume workflows. That is a future enhancement.
