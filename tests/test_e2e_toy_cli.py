"""End-to-end tests of the ``smaug`` CLI driving real toy-Branin optimizations.

These exercise the production path (``cli`` -> ``optimize_runner`` ->
``AsyncSimOptAgent`` -> ``AsyncSimAgent`` -> toy tools) in-process, using the
tiny, fast configuration from ``conftest.py``. Assertions target the persisted
run artifacts (``status.json``, ``job_registry.json``, ``bo_diagnostics.json``,
``events.log``) and command output, never intermediate timing.
"""

import csv
import json
from pathlib import Path

import pytest
from conftest import GP_JITTER_FILTER, ToyConfigs, find_run_dirs, write_yaml

from smaug import cli

pytestmark = pytest.mark.filterwarnings(GP_JITTER_FILTER)


def _load(path: Path) -> dict[str, object]:
    """Read a JSON object from ``path``.

    Args:
        path: JSON file to read.

    Returns:
        The decoded object.
    """
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_submit_completes_and_writes_artifacts(
    completed_run: tuple[ToyConfigs, Path],
) -> None:
    """A submit runs to completion and leaves consistent run artifacts."""
    _, run_dir = completed_run
    for name in (
        "status.json",
        "job_registry.json",
        "run_spec.json",
        "bo_diagnostics.json",
        "events.log",
        "toolpack.resolved.json",
    ):
        assert (run_dir / name).is_file(), name

    status = _load(run_dir / "status.json")
    assert status["done"] is True
    assert status["error"] is None
    assert status["completed"] == status["total_evals"] == 5
    assert status["in_flight"] == 0
    assert status["run_id"] == run_dir.name
    assert isinstance(status["best_metric"], float)
    assert set(status["best_params"]) == {"x1", "x2"}

    registry = _load(run_dir / "job_registry.json")
    completed = registry["completed_jobs"]
    assert len(completed) == 5
    assert registry["active_jobs"] == {}
    metrics = [job["metric_value"] for job in completed.values()]
    # The reported best is the minimum observed metric (goal: min).
    assert status["best_metric"] == pytest.approx(min(metrics))

    spec = _load(run_dir / "run_spec.json")
    assert spec["total_evals"] == 5
    assert spec["optimizer"]["sobol"]["seed"] == 0

    events = (run_dir / "events.log").read_text(encoding="utf-8")
    assert "run_started" in events
    assert "run_finished | state=completed" in events


def test_bo_diagnostics_cover_init_and_model_phases(
    completed_run: tuple[ToyConfigs, Path],
) -> None:
    """Diagnostics are recorded for the Sobol phase and for fitted-GP ticks."""
    _, run_dir = completed_run
    diag = _load(run_dir / "bo_diagnostics.json")
    ticks = diag["ticks"]
    assert ticks, "expected at least one diagnostics tick"
    indices = [t["tick_index"] for t in ticks]
    assert indices == sorted(indices)
    assert all(t["resume_generation"] == 0 for t in ticks)
    # With 3 Sobol + 2 BO trials, at least one tick fits a GP surrogate.
    assert any(t.get("gp") for t in ticks)


def test_status_prints_status_json(
    completed_run: tuple[ToyConfigs, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``smaug status`` prints the run's status.json."""
    _, run_dir = completed_run
    assert cli.main(["status", "--run-dir", str(run_dir)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == _load(run_dir / "status.json")


def test_logs_prints_events(
    completed_run: tuple[ToyConfigs, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """``smaug logs`` prints the event log."""
    _, run_dir = completed_run
    assert cli.main(["logs", "--run-dir", str(run_dir)]) == 0
    out = capsys.readouterr().out
    assert "run_started" in out
    assert "run_finished" in out


def test_logs_follow_stops_on_keyboard_interrupt(
    completed_run: tuple[ToyConfigs, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``smaug logs --follow`` exits cleanly when interrupted while waiting."""
    _, run_dir = completed_run

    def _interrupt(_seconds: float) -> None:
        """Stand in for the follow loop's sleep and simulate Ctrl-C."""
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", _interrupt)
    assert cli.main(["logs", "--run-dir", str(run_dir), "--follow"]) == 0
    assert "run_finished" in capsys.readouterr().out


def test_export_csv_default_and_explicit_path(
    completed_run: tuple[ToyConfigs, Path], tmp_path: Path
) -> None:
    """``smaug export-csv`` writes one row per completed job with all params."""
    _, run_dir = completed_run
    registry = _load(run_dir / "job_registry.json")["completed_jobs"]

    out = tmp_path / "explicit.csv"
    assert cli.main(["export-csv", "--run-dir", str(run_dir), "--out", str(out)]) == 0
    assert cli.main(["export-csv", "--run-dir", str(run_dir)]) == 0
    default = run_dir / "metrics.csv"

    for path in (out, default):
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert rows and set(rows[0]) == {"job_id", "x1", "x2", "metric"}
        assert {r["job_id"] for r in rows} == set(registry)
        for row in rows:
            job = registry[row["job_id"]]
            assert float(row["metric"]) == pytest.approx(job["metric_value"])
            assert float(row["x1"]) == pytest.approx(job["params"]["x1"])


def test_diagnose_text_json_and_out(
    completed_run: tuple[ToyConfigs, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``smaug diagnose`` renders text, JSON, and writes to ``--out``."""
    _, run_dir = completed_run

    assert cli.main(["diagnose", "--run-dir", str(run_dir)]) == 0
    text = capsys.readouterr().out
    assert f"BO Health Report — run {run_dir.name}" in text
    assert "HEADLINE:" in text

    assert cli.main(["diagnose", "--run-dir", str(run_dir), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["run_id"] == run_dir.name
    assert report["dim"] == 2
    assert report["param_names"] == ["x1", "x2"]
    assert report["degraded"] is False
    assert len(report["diagnostics"]) == 7  # diagnostics A-G

    out = tmp_path / "report.json"
    argv = ["diagnose", "--run-dir", str(run_dir), "--json", "--out", str(out)]
    assert cli.main(argv) == 0
    assert _load(out) == report


@pytest.mark.parametrize("command", ["status", "logs", "export-csv", "diagnose"])
def test_read_commands_reject_missing_run_dir(
    command: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Read-only commands return 2 when the run directory or its files are absent."""
    missing = tmp_path / "does-not-exist"
    assert cli.main([command, "--run-dir", str(missing)]) == 2
    assert "not found" in capsys.readouterr().out


@pytest.mark.parametrize("cancel", [False, True])
def test_stop_writes_flag(tmp_path: Path, cancel: bool) -> None:
    """``smaug stop`` writes a user stop.flag with the cancel directive."""
    argv = ["stop", "--run-dir", str(tmp_path)]
    if cancel:
        argv.append("--cancel-sim-jobs")
    assert cli.main(argv) == 0
    flag = _load(tmp_path / "stop.flag")
    assert flag == {"cancel_jobs": cancel, "cancel_reason": "user"}


def test_stop_rejects_missing_run_dir(tmp_path: Path) -> None:
    """``smaug stop`` returns 2 for a nonexistent run directory."""
    assert cli.main(["stop", "--run-dir", str(tmp_path / "nope")]) == 2


def test_resume_extends_budget_in_same_run(toy_configs: ToyConfigs) -> None:
    """Resuming with a larger budget continues the same run and its history."""
    assert toy_configs.submit() == 0
    run_dir = toy_configs.only_run_dir()
    first = _load(run_dir / "job_registry.json")["completed_jobs"]
    assert len(first) == 5

    override = write_yaml(toy_configs.root / "resume.yaml", {"total_evals": 7})
    argv = ["resume", "--toolpack", str(toy_configs.toolpack)]
    argv += ["--run-dir", str(run_dir), "--run-spec", str(override)]
    argv += ["--status-interval", "0.05"]
    assert cli.main(argv) == 0

    # Resume reuses the run directory rather than creating a new one.
    assert find_run_dirs(toy_configs.workspace) == [run_dir]

    status = _load(run_dir / "status.json")
    assert status["done"] is True
    assert status["completed"] == status["total_evals"] == 7

    resumed = _load(run_dir / "job_registry.json")["completed_jobs"]
    assert len(resumed) == 7
    # Every pre-resume job is preserved unchanged.
    for job_id, job in first.items():
        assert resumed[job_id]["metric_value"] == job["metric_value"]

    # The merged spec is persisted, and post-resume diagnostics continue the
    # tick counter in a new resume generation.
    assert _load(run_dir / "run_spec.json")["total_evals"] == 7
    ticks = _load(run_dir / "bo_diagnostics.json")["ticks"]
    generations = {t["resume_generation"] for t in ticks}
    assert generations == {0, 1}
    indices = [t["tick_index"] for t in ticks]
    assert indices == sorted(indices) and len(set(indices)) == len(indices)
