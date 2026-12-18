"""Tests for prepare_run_directory() function."""

import os
import json
import time
import tempfile
import shutil
from pathlib import Path

from smaug.orchestrator.optimize_runner import prepare_run_directory


def test_prepare_run_directory_creates_structure() -> None:
    """Test that prepare_run_directory creates directory and config files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        workspace = tmpdir
        run_prefix = "test_opt"

        toolpack_raw = {
            "version": 1,
            "workspace": workspace,
            "tools": {"setup": "test.tool:setup"},
        }

        run_spec = {
            "setup_tool_name": "setup",
            "space": {"x": [0.0, 1.0]},
            "goal": "max",
            "total_evals": 10,
        }

        # Call prepare_run_directory
        run_dir, run_id = prepare_run_directory(
            workspace=workspace,
            run_prefix=run_prefix,
            setup_tool_name="setup",
            toolpack_raw=toolpack_raw,
            run_spec=run_spec,
        )

        # Verify directory exists
        assert os.path.exists(run_dir), f"Run directory not created: {run_dir}"
        assert os.path.isdir(run_dir), f"Run directory is not a directory: {run_dir}"

        # Verify directory layout: {run_prefix}_{setup_tool_name}/{run_id}
        assert os.path.basename(run_dir) == run_id, (
            f"Run directory basename should be run_id: {run_dir}"
        )
        parent_name = os.path.basename(os.path.dirname(run_dir))
        assert parent_name == f"{run_prefix}_setup", (
            f"Parent directory name mismatch: {parent_name}"
        )
        assert run_id.startswith("opt-"), f"Unexpected run_id format: {run_id}"

        # Verify toolpack.resolved.json exists and has correct content
        toolpack_path = os.path.join(run_dir, "toolpack.resolved.json")
        assert os.path.exists(toolpack_path), "toolpack.resolved.json not created"

        with open(toolpack_path) as f:
            saved_toolpack = json.load(f)
        assert saved_toolpack == toolpack_raw, "Toolpack content mismatch"

        # Verify run_spec.json exists and has correct content
        run_spec_path = os.path.join(run_dir, "run_spec.json")
        assert os.path.exists(run_spec_path), "run_spec.json not created"

        with open(run_spec_path) as f:
            saved_run_spec = json.load(f)
        assert saved_run_spec == run_spec, "Run spec content mismatch"

        # Verify events.log exists and has creation event
        events_path = os.path.join(run_dir, "events.log")
        assert os.path.exists(events_path), "events.log not created"

        with open(events_path) as f:
            events = f.read()
        assert "run_directory_created" in events, "Creation event not logged"
        assert run_dir in events, "Run directory path not in events"


def test_prepare_run_directory_unique_names() -> None:
    """Test that multiple calls create unique directories."""
    with tempfile.TemporaryDirectory() as tmpdir:
        workspace = tmpdir
        run_prefix = "test_opt"

        toolpack_raw = {"version": 1}
        run_spec = {"setup_tool_name": "setup"}

        # Create multiple run directories
        run_dirs = []
        for _ in range(3):
            run_dir, _ = prepare_run_directory(
                workspace=workspace,
                run_prefix=run_prefix,
                setup_tool_name="setup",
                toolpack_raw=toolpack_raw,
                run_spec=run_spec,
            )
            run_dirs.append(run_dir)
            # run_id is derived from a millisecond timestamp; ensure successive
            # calls land in distinct milliseconds to avoid collisions.
            time.sleep(0.002)

        # Verify all directories are unique
        assert len(set(run_dirs)) == 3, "Run directories are not unique"

        # Verify all directories exist
        for run_dir in run_dirs:
            assert os.path.exists(run_dir), f"Run directory not found: {run_dir}"


def test_prepare_run_directory_nested_workspace() -> None:
    """Test that prepare_run_directory works with nested workspace paths."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create nested workspace
        workspace = os.path.join(tmpdir, "nested", "workspace")
        os.makedirs(workspace, exist_ok=True)

        run_prefix = "test_opt"
        toolpack_raw = {"version": 1}
        run_spec = {"setup_tool_name": "setup"}

        run_dir, _ = prepare_run_directory(
            workspace=workspace,
            run_prefix=run_prefix,
            setup_tool_name="setup",
            toolpack_raw=toolpack_raw,
            run_spec=run_spec,
        )

        # Verify directory is in correct location
        assert run_dir.startswith(workspace), (
            f"Run directory not in workspace: {run_dir}"
        )
        assert os.path.exists(run_dir), f"Run directory not created: {run_dir}"


if __name__ == "__main__":
    test_prepare_run_directory_creates_structure()
    print("Great! test_prepare_run_directory_creates_structure passed")

    test_prepare_run_directory_unique_names()
    print("Great! test_prepare_run_directory_unique_names passed")

    test_prepare_run_directory_nested_workspace()
    print("Great! test_prepare_run_directory_nested_workspace passed")

    print("\nAll tests passed!")
