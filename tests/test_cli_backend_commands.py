"""Tests for submit-backend and resume-backend CLI commands."""

import os
import json
import tempfile
import shutil
from unittest.mock import patch, MagicMock
from langchain_core.tools import tool

from smaug.cli import cmd_submit_backend, parse_sbatch_output


# Create mock tools that satisfy the toolpack validation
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

# NOTE: `cmd_resume_backend` is not tested here.


def test_parse_sbatch_output() -> None:
    """Test parsing SLURM job ID from sbatch output."""
    # Standard output format
    output = "Submitted batch job 123456\n"
    job_id = parse_sbatch_output(output)
    assert job_id == "123456"

    # With extra text
    output = "Some warning\nSubmitted batch job 789012\nMore text"
    job_id = parse_sbatch_output(output)
    assert job_id == "789012"

    # Invalid format should raise
    try:
        parse_sbatch_output("No job ID here")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "Could not parse job ID" in str(e)


def test_submit_backend_missing_sbatch() -> None:
    """Test submit-backend when sbatch is not available."""
    # Mock the tool imports
    with patch("smaug.toolpack._import_ref") as mock_import:
        def import_side_effect(ref: str) -> None:
            if "setup" in ref:
                return mock_setup_tool
            elif "submit" in ref:
                return mock_submit_tool
            elif "job_status" in ref:
                return mock_job_status_tool
            elif "postprocess" in ref:
                return mock_postprocess_tool
            raise ImportError(f"Unknown ref: {ref}")

        mock_import.side_effect = import_side_effect

        _test_submit_backend_missing_sbatch_impl()


def _test_submit_backend_missing_sbatch_impl() -> None:
    """Implementation of test_submit_backend_missing_sbatch."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create minimal YAML files
        toolpack_path = os.path.join(tmpdir, "toolpack.yaml")
        with open(toolpack_path, "w") as f:
            f.write(f"""
version: 1
workspace: {tmpdir}
tools:
  setup: test.tool:setup
  submit: test.tool:submit
  job_status: test.tool:job_status
  postprocess: test.tool:postprocess
""")

        run_spec_path = os.path.join(tmpdir, "run_spec.yaml")
        with open(run_spec_path, "w") as f:
            f.write("""
setup_tool_name: setup
space:
  x: [0.0, 1.0]
goal: max
total_evals: 10
""")

        submit_config_path = os.path.join(tmpdir, "submit_opt.yaml")
        with open(submit_config_path, "w") as f:
            f.write("""
version: 1
partition: standard
time: "01:00:00"
""")

        # Mock argparse namespace
        ns = MagicMock()
        ns.toolpack = toolpack_path
        ns.run_spec = run_spec_path
        ns.submit_config = submit_config_path

        # Mock subprocess.run to simulate missing sbatch
        with patch("smaug.cli.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError("sbatch not found")

            result = cmd_submit_backend(ns)
            assert result == 4  # Error code for sbatch failure


def test_submit_backend_creates_files() -> None:
    """Test that submit-backend creates expected files."""
    # Mock the tool imports
    with patch("smaug.toolpack._import_ref") as mock_import:
        def import_side_effect(ref: str) -> None:
            if "setup" in ref:
                return mock_setup_tool
            elif "submit" in ref:
                return mock_submit_tool
            elif "job_status" in ref:
                return mock_job_status_tool
            elif "postprocess" in ref:
                return mock_postprocess_tool
            raise ImportError(f"Unknown ref: {ref}")

        mock_import.side_effect = import_side_effect

        _test_submit_backend_creates_files_impl()


def _test_submit_backend_creates_files_impl() -> None:
    """Implementation of test_submit_backend_creates_files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        workspace = os.path.join(tmpdir, "workspace")
        os.makedirs(workspace)

        # Create minimal YAML files
        toolpack_path = os.path.join(tmpdir, "toolpack.yaml")
        with open(toolpack_path, "w") as f:
            f.write(f"""
version: 1
workspace: {workspace}
tools:
  setup: test.tool:setup
  submit: test.tool:submit
  job_status: test.tool:job_status
  postprocess: test.tool:postprocess
""")

        run_spec_path = os.path.join(tmpdir, "run_spec.yaml")
        with open(run_spec_path, "w") as f:
            f.write("""
setup_tool_name: setup
space:
  x: [0.0, 1.0]
goal: max
total_evals: 10
run_prefix: test_opt
""")

        submit_config_path = os.path.join(tmpdir, "submit_opt.yaml")
        with open(submit_config_path, "w") as f:
            f.write("""
version: 1
partition: standard
time: "01:00:00"
""")

        # Mock argparse namespace
        ns = MagicMock()
        ns.toolpack = toolpack_path
        ns.run_spec = run_spec_path
        ns.submit_config = submit_config_path

        # Mock subprocess.run to simulate successful sbatch
        with patch("smaug.cli.subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.stdout = "Submitted batch job 123456\n"
            mock_run.return_value = mock_result

            result = cmd_submit_backend(ns)

            # Should succeed
            assert result == 0

            # Verify sbatch was called
            assert mock_run.called

            # Find the created run directory. The layout is
            # {workspace}/{run_prefix}_{setup_tool_name}/{run_id}, so the run
            # directory is nested one level below the prefix directory.
            prefix_dirs = [
                d for d in os.listdir(workspace) if d.startswith("test_opt_")
            ]
            assert len(prefix_dirs) == 1
            prefix_dir = os.path.join(workspace, prefix_dirs[0])
            run_ids = [
                d for d in os.listdir(prefix_dir) if d.startswith("opt-")
            ]
            assert len(run_ids) == 1
            run_dir = os.path.join(prefix_dir, run_ids[0])

            # Verify expected files exist
            assert os.path.exists(os.path.join(run_dir, "orchestrator.sbatch"))
            assert os.path.exists(os.path.join(run_dir, "toolpack.resolved.json"))
            assert os.path.exists(os.path.join(run_dir, "run_spec.json"))
            assert os.path.exists(os.path.join(run_dir, "submit_config.json"))
            assert os.path.exists(os.path.join(run_dir, "orchestrator_job_id.txt"))
            assert os.path.exists(os.path.join(run_dir, "events.log"))

            # Verify job ID was written
            with open(os.path.join(run_dir, "orchestrator_job_id.txt")) as f:
                job_id = f.read().strip()
            assert job_id == "123456"

            # Verify sbatch script contains expected content
            with open(os.path.join(run_dir, "orchestrator.sbatch")) as f:
                script = f.read()
            assert "#SBATCH --partition=standard" in script
            assert "#SBATCH --time=01:00:00" in script
            assert f"--run-dir {run_dir}" in script


if __name__ == "__main__":
    test_parse_sbatch_output()
    print("Great! test_parse_sbatch_output passed")

    test_submit_backend_missing_sbatch()
    print("Great! test_submit_backend_missing_sbatch passed")

    test_submit_backend_creates_files()
    print("Great! test_submit_backend_creates_files passed")

    print("\nAll tests passed!")
