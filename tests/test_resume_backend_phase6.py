"""Tests for Phase 6 resume-backend functionality.

Phase 6 makes `smaug resume-backend` work end-to-end on the SLURM backend. The
key pieces exercised here are:

1. `generate_sbatch_script(..., resume=True, space_change_policy=...)` emits a
   resume invocation with the top-level `--resume` dispatch flag and the correct
   space-change flags.
2. The fresh-run path (`resume=False`) is unchanged and still requires a
   run-spec.
3. `optimize_runner._dispatch` routes to `resume_main` when `--resume` is
   present and to `main` otherwise, stripping the flag before delegating.
4. `cmd_resume_backend` fails fast (before submitting to SLURM) when a requested
   parameter-space change violates the policy.
"""

import os
import tempfile
from unittest.mock import patch, MagicMock

from langchain_core.tools import tool

from smaug.orchestrator import optimize_runner
from smaug.orchestrator.sbatch_generator import generate_sbatch_script


# ---------------------------------------------------------------------------
# Mock tools shared across tests (mirror the toolpack argument-schema contract).
# ---------------------------------------------------------------------------
@tool
def mock_setup_tool(PATH_TO_DECK: str, DECK_FILE: str) -> str:
    """Mock setup tool."""
    return "setup complete"


@tool
def mock_submit_tool(PATH_TO_DECK: str, DECK_FILE: str) -> str:
    """Mock submit tool."""
    return "job_12345"


@tool
def mock_job_status_tool(PATH_TO_OUTPUT: str, SIM_OUTPUT_FILE: str, job_id: str) -> str:
    """Mock job status tool."""
    return "COMPLETED"


@tool
def mock_postprocess_tool(PATH_TO_OUTPUT: str, SIM_OUTPUT_FILE: str) -> str:
    """Mock postprocess tool."""
    return "42.0"


def _import_side_effect(ref: str) -> object:
    """Route toolpack tool-import refs to the mock tools above."""
    if "setup" in ref:
        return mock_setup_tool
    elif "submit" in ref:
        return mock_submit_tool
    elif "job_status" in ref:
        return mock_job_status_tool
    elif "postprocess" in ref:
        return mock_postprocess_tool
    raise ImportError(f"Unknown ref: {ref}")


# ---------------------------------------------------------------------------
# generate_sbatch_script: resume mode
# ---------------------------------------------------------------------------
def test_generate_sbatch_script_resume_with_policy() -> None:
    """Resume mode emits --resume, --run-dir, and space-change flags."""
    submit_config = {
        "partition": "standard",
        "time": "01:00:00",
        "nodes": 1,
        "ntasks_per_node": 1,
        "cpus_per_task": 1,
    }
    script = generate_sbatch_script(
        toolpack_path="/path/to/toolpack.yaml",
        run_spec_path="/path/to/override.run.yaml",
        submit_config=submit_config,
        run_dir="/path/to/run_dir",
        tick_seconds=20.0,
        run_prefix="test_opt",
        resume=True,
        space_change_policy={
            "allow_additions": True,
            "allow_removals": True,
            "new_param_default": 0.25,
        },
    )

    # Dispatch flag routes the compute-node process to resume_main.
    assert "--resume" in script
    # Resume attaches to the existing run directory.
    assert "--run-dir /path/to/run_dir" in script
    # Override spec is forwarded when supplied.
    assert "--run-spec /path/to/override.run.yaml" in script
    # Policy flags propagate to the backend.
    assert "--allow-space-additions" in script
    assert "--allow-space-removals" in script
    assert "--new-param-default 0.25" in script
    assert "--status-interval 20.0" in script


def test_generate_sbatch_script_resume_no_override_spec() -> None:
    """Resume without an override spec omits --run-spec but keeps --resume."""
    submit_config = {
        "partition": "standard",
        "time": "01:00:00",
        "nodes": 1,
        "ntasks_per_node": 1,
        "cpus_per_task": 1,
    }
    script = generate_sbatch_script(
        toolpack_path="/path/to/toolpack.yaml",
        run_spec_path=None,  # No override -> resume_main loads saved base spec.
        submit_config=submit_config,
        run_dir="/path/to/run_dir",
        resume=True,
        space_change_policy=None,  # No space changes requested.
    )

    assert "--resume" in script
    assert "--run-dir /path/to/run_dir" in script
    assert "--run-spec" not in script
    # With no policy, no space-change flags should appear.
    assert "--allow-space-additions" not in script
    assert "--allow-space-removals" not in script


def test_generate_sbatch_script_fresh_unchanged() -> None:
    """Fresh-run mode (resume=False) still emits --run-spec and no --resume."""
    submit_config = {
        "partition": "standard",
        "time": "01:00:00",
        "nodes": 1,
        "ntasks_per_node": 1,
        "cpus_per_task": 1,
    }
    script = generate_sbatch_script(
        toolpack_path="/path/to/toolpack.yaml",
        run_spec_path="/path/to/run_spec.yaml",
        submit_config=submit_config,
        run_dir="/path/to/run_dir",
    )
    assert "--resume" not in script
    assert "--run-spec /path/to/run_spec.yaml" in script
    assert "--run-dir /path/to/run_dir" in script


def test_generate_sbatch_script_fresh_requires_run_spec() -> None:
    """A fresh run with no run_spec_path is a programming error -> ValueError."""
    submit_config = {
        "partition": "standard",
        "time": "01:00:00",
        "nodes": 1,
        "ntasks_per_node": 1,
        "cpus_per_task": 1,
    }
    try:
        generate_sbatch_script(
            toolpack_path="/path/to/toolpack.yaml",
            run_spec_path=None,
            submit_config=submit_config,
            run_dir="/path/to/run_dir",
            resume=False,
        )
        assert False, "Expected ValueError when resume=False and run_spec_path=None"
    except ValueError as e:
        assert "run_spec_path is required" in str(e)


# ---------------------------------------------------------------------------
# optimize_runner._dispatch routing
# ---------------------------------------------------------------------------
def test_dispatch_routes_to_resume_main_and_strips_flag() -> None:
    """--resume routes to resume_main; the flag is stripped before delegating."""
    with (
        patch.object(optimize_runner, "resume_main") as mock_resume,
        patch.object(optimize_runner, "main") as mock_main,
    ):
        mock_resume.return_value = 0
        argv = ["--resume", "--toolpack", "tp.yaml", "--run-dir", "rd"]
        rc = optimize_runner._dispatch(argv)

        assert rc == 0
        mock_main.assert_not_called()
        mock_resume.assert_called_once()
        # The dispatch-only flag must not leak into resume_main's parser.
        forwarded = mock_resume.call_args.args[0]
        assert "--resume" not in forwarded
        assert forwarded == ["--toolpack", "tp.yaml", "--run-dir", "rd"]


def test_dispatch_routes_to_main_without_flag() -> None:
    """Without --resume, dispatch delegates to main() unchanged."""
    with (
        patch.object(optimize_runner, "resume_main") as mock_resume,
        patch.object(optimize_runner, "main") as mock_main,
    ):
        mock_main.return_value = 0
        argv = ["--toolpack", "tp.yaml", "--run-spec", "rs.yaml"]
        rc = optimize_runner._dispatch(argv)

        assert rc == 0
        mock_resume.assert_not_called()
        mock_main.assert_called_once_with(argv)


# ---------------------------------------------------------------------------
# cmd_resume_backend fail-fast space-change validation
# ---------------------------------------------------------------------------
def _write_run_dir_with_base_spec(tmpdir: str) -> tuple[str, str]:
    """Create a run directory with a base run_spec.json and submit_config.json.

    Returns:
        Tuple of (run_dir, workspace) absolute paths.
    """
    import json

    workspace = os.path.join(tmpdir, "workspace")
    run_dir = os.path.join(workspace, "test_opt_setup", "opt-run")
    os.makedirs(run_dir)

    base_spec = {
        "setup_tool_name": "setup",
        "space": {"x": [0.0, 1.0], "y": [0.0, 1.0]},
        "goal": "max",
        "total_evals": 10,
        "run_prefix": "test_opt",
    }
    with open(os.path.join(run_dir, "run_spec.json"), "w") as f:
        json.dump(base_spec, f)

    # Minimal saved submit_config so resume-backend can load it without --submit-config.
    with open(os.path.join(run_dir, "submit_config.json"), "w") as f:
        json.dump(
            {
                "partition": "standard",
                "time": "01:00:00",
                "nodes": 1,
                "ntasks_per_node": 1,
                "cpus_per_task": 1,
            },
            f,
        )
    return run_dir, workspace


def test_resume_backend_fails_fast_on_disallowed_addition() -> None:
    """Adding a parameter without --allow-space-additions is rejected pre-submit."""
    from smaug.cli import cmd_resume_backend

    with patch("smaug.toolpack._import_ref") as mock_import:
        mock_import.side_effect = _import_side_effect

        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir, workspace = _write_run_dir_with_base_spec(tmpdir)

            # Toolpack YAML pointing at the same workspace.
            toolpack_path = os.path.join(tmpdir, "toolpack.yaml")
            with open(toolpack_path, "w") as f:
                f.write(
                    "version: 1\n"
                    f"workspace: {workspace}\n"
                    "tools:\n"
                    "  setup: test.tool:setup\n"
                    "  submit: test.tool:submit\n"
                    "  job_status: test.tool:job_status\n"
                    "  postprocess: test.tool:postprocess\n"
                )

            # Override spec ADDS parameter 'z' -> violates default (no additions).
            override_path = os.path.join(tmpdir, "override.run.yaml")
            with open(override_path, "w") as f:
                f.write(
                    "setup_tool_name: setup\n"
                    "space:\n"
                    "  x: [0.0, 1.0]\n"
                    "  y: [0.0, 1.0]\n"
                    "  z: [0.0, 1.0]\n"
                    "goal: max\n"
                    "total_evals: 10\n"
                )

            ns = MagicMock()
            ns.toolpack = toolpack_path
            ns.run_dir = run_dir
            ns.submit_config = None  # use saved submit_config.json
            ns.run_spec = override_path
            ns.allow_space_additions = False  # <-- disallowed
            ns.allow_space_removals = False
            ns.new_param_default = 0.5

            # sbatch must NOT be invoked because validation fails first.
            with patch("smaug.cli.subprocess.run") as mock_run:
                rc = cmd_resume_backend(ns)
                assert rc == 3
                mock_run.assert_not_called()


def test_resume_backend_allows_addition_with_flag() -> None:
    """With --allow-space-additions, resume-backend proceeds to submit."""
    from smaug.cli import cmd_resume_backend

    with patch("smaug.toolpack._import_ref") as mock_import:
        mock_import.side_effect = _import_side_effect

        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir, workspace = _write_run_dir_with_base_spec(tmpdir)

            toolpack_path = os.path.join(tmpdir, "toolpack.yaml")
            with open(toolpack_path, "w") as f:
                f.write(
                    "version: 1\n"
                    f"workspace: {workspace}\n"
                    "tools:\n"
                    "  setup: test.tool:setup\n"
                    "  submit: test.tool:submit\n"
                    "  job_status: test.tool:job_status\n"
                    "  postprocess: test.tool:postprocess\n"
                )

            override_path = os.path.join(tmpdir, "override.run.yaml")
            with open(override_path, "w") as f:
                f.write(
                    "setup_tool_name: setup\n"
                    "space:\n"
                    "  x: [0.0, 1.0]\n"
                    "  y: [0.0, 1.0]\n"
                    "  z: [0.0, 1.0]\n"
                    "goal: max\n"
                    "total_evals: 10\n"
                )

            ns = MagicMock()
            ns.toolpack = toolpack_path
            ns.run_dir = run_dir
            ns.submit_config = None
            ns.run_spec = override_path
            ns.allow_space_additions = True  # <-- now allowed
            ns.allow_space_removals = False
            ns.new_param_default = 0.5

            with patch("smaug.cli.subprocess.run") as mock_run:
                mock_result = MagicMock()
                mock_result.stdout = "Submitted batch job 555\n"
                mock_run.return_value = mock_result

                rc = cmd_resume_backend(ns)
                assert rc == 0
                # Validation passed, so sbatch should have been invoked.
                assert mock_run.called

                # Generated resume script should carry the resume flags.
                script_path = os.path.join(run_dir, "orchestrator_resume.sbatch")
                assert os.path.exists(script_path)
                with open(script_path) as f:
                    script = f.read()
                assert "--resume" in script
                assert "--allow-space-additions" in script
                assert f"--run-dir {run_dir}" in script


if __name__ == "__main__":
    test_generate_sbatch_script_resume_with_policy()
    print("Great! test_generate_sbatch_script_resume_with_policy passed")

    test_generate_sbatch_script_resume_no_override_spec()
    print("Great! test_generate_sbatch_script_resume_no_override_spec passed")

    test_generate_sbatch_script_fresh_unchanged()
    print("Great! test_generate_sbatch_script_fresh_unchanged passed")

    test_generate_sbatch_script_fresh_requires_run_spec()
    print("Great! test_generate_sbatch_script_fresh_requires_run_spec passed")

    test_dispatch_routes_to_resume_main_and_strips_flag()
    print("Great! test_dispatch_routes_to_resume_main_and_strips_flag passed")

    test_dispatch_routes_to_main_without_flag()
    print("Great! test_dispatch_routes_to_main_without_flag passed")

    test_resume_backend_fails_fast_on_disallowed_addition()
    print("Great! test_resume_backend_fails_fast_on_disallowed_addition passed")

    test_resume_backend_allows_addition_with_flag()
    print("Great! test_resume_backend_allows_addition_with_flag passed")

    print("\nAll Phase 6 tests passed!")
