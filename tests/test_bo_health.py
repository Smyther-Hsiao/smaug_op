"""Tests for the BO health analysis library (``smaug.reporting.bo_health``).

These cover the numpy-only read path: the expected-distance yardstick, each
diagnostic A-G on synthetic ``bo_diagnostics.json`` fixtures, graceful
degradation when the file is absent, ``BoHealthReport`` JSON round-trip, and the
constraint that recommendations reference only exposed ``optimizer:`` knobs.
"""

import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from smaug.reporting.bo_health import (
    BoHealthReport,
    DiagnosticResult,
    build_bo_health_report,
    expected_unit_cube_distance,
    load_bo_diagnostics,
    render_report_text,
)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------
def _write_run(
    tmp_path: Path,
    *,
    bo_diag: dict[str, Any] | None = None,
    run_spec: dict[str, Any] | None = None,
    registry: dict[str, Any] | None = None,
    status: dict[str, Any] | None = None,
) -> str:
    """Write whichever run-directory JSON files are provided.

    Args:
        tmp_path: Directory to use as the run directory.
        bo_diag: Payload for ``bo_diagnostics.json``, or None to omit it.
        run_spec: Payload for ``run_spec.json``, or None to omit it.
        registry: Payload for ``job_registry.json``, or None to omit it.
        status: Payload for ``status.json``, or None to omit it.

    Returns:
        The run directory path as a string.
    """
    d = str(tmp_path)
    # A run dir must contain BOTH status.json and job_registry.json for the CLI
    # _check_run_dir; the library only needs whatever is present.
    files = {
        "run_spec.json": run_spec,
        "job_registry.json": registry,
        "status.json": status,
        "bo_diagnostics.json": bo_diag,
    }
    for name, payload in files.items():
        if payload is not None:
            # Context manager so the handle is closed (no ResourceWarning).
            with open(os.path.join(d, name), "w") as f:
                json.dump(payload, f)
    return d


def _reference(dim: int = 2) -> dict[str, float]:
    """Build the ``reference`` block for a ``dim``-dimensional envelope."""
    return {
        "expected_uniform_distance": expected_unit_cube_distance(dim),
        "gp_min_samples": max(3, dim + 1),
        "botorch_default_lengthscale_median": math.exp(math.sqrt(2.0)) * math.sqrt(dim),
    }


def _bo_tick(
    *,
    tick_index: int = 1,
    lengthscales: tuple[float, ...] = (0.5, 0.5),
    noise: float = 1e-4,
    outputscale: float | None = 0.8,
    fit_ok: bool = True,
    cholesky_retries: int | None = None,
    acq_log: float = -4.0,
    proposed: tuple[float, float] = (0.5, 0.5),
    mean_pd: float = 0.4,
    min_pd: float = 0.1,
    nn_dist: float = 0.1,
    y_mean: float = 1.5,
    y_std: float = 0.5,
    warning: str | None = None,
) -> dict[str, Any]:
    """Build one synthetic BO-phase tick record with overridable fields."""
    gp = {"fit_ok": fit_ok, "lengthscales": list(lengthscales), "noise": noise}
    if outputscale is not None:
        gp["outputscale"] = outputscale
    if cholesky_retries is not None:
        gp["cholesky_retries_used"] = cholesky_retries
    if warning is not None:
        gp["warning"] = warning
    return {
        "tick_index": tick_index,
        "resume_generation": 0,
        "phase": "bo",
        "n_train": 5,
        "n_pending": 1,
        "gp": gp,
        "acquisition": {
            "log_value": acq_log,
            "value": math.exp(acq_log),
            "proposed_x01": list(proposed),
            "proposed_params": {"a": proposed[0], "b": proposed[1]},
        },
        "data_geometry": {
            "min_pairwise_dist01": min_pd,
            "mean_pairwise_dist01": mean_pd,
            "nn_dist_of_proposal": nn_dist,
            "y_mean_raw": y_mean,
            "y_std_raw": y_std,
        },
    }


def _envelope(
    ticks: list[dict[str, Any]], dim: int = 2, goal: str = "max"
) -> dict[str, Any]:
    """Wrap ticks in a ``bo_diagnostics.json`` envelope."""
    return {
        "version": 1,
        "run_id": "opt-test",
        "goal": goal,
        "dim": dim,
        "param_names": ["a", "b"],
        "optimizer_resolved": {},
        "reference": _reference(dim),
        "ticks": ticks,
    }


def _run_spec(optimizer: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a minimal two-parameter run-spec, optionally with ``optimizer:``."""
    rs = {
        "goal": "max",
        "space": {
            "a": {"type": "real", "low": 0.0, "high": 1.0},
            "b": {"type": "real", "low": 0.0, "high": 1.0},
        },
    }
    if optimizer is not None:
        rs["optimizer"] = optimizer
    return rs


def _find(report: BoHealthReport, diag_id: str) -> DiagnosticResult:
    """Return the diagnostic with id ``diag_id`` or fail the test."""
    for d in report.diagnostics:
        if d.id == diag_id:
            return d
    raise AssertionError(f"diagnostic {diag_id} not found")


# ---------------------------------------------------------------------------
# Test 1: expected_unit_cube_distance
# ---------------------------------------------------------------------------
def test_expected_distance_d1_is_one_third() -> None:
    """In one dimension the expected distance is 1/3."""
    assert expected_unit_cube_distance(1) == pytest.approx(1.0 / 3.0, abs=1e-6)


def test_expected_distance_matches_monte_carlo() -> None:
    """Expected distance agrees with a Monte Carlo estimate."""
    rng = np.random.default_rng(0)
    for d in (2, 3):
        n = 400_000
        x = rng.random((n, d))
        y = rng.random((n, d))
        mc = float(np.sqrt(((x - y) ** 2).sum(axis=1)).mean())
        assert expected_unit_cube_distance(d) == pytest.approx(mc, abs=5e-3)


def test_expected_distance_rejects_bad_input() -> None:
    """Non-positive or non-integer dimensions raise ValueError."""
    with pytest.raises(ValueError):
        expected_unit_cube_distance(0)
    with pytest.raises(ValueError):
        expected_unit_cube_distance(1.5)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Test 2: diagnostics A-G on synthetic fixtures
# ---------------------------------------------------------------------------
def test_diagnostic_a_oversmoothing_warns_and_recommends_shorten(tmp_path: Path) -> None:
    """Diagnostic A warns on oversmoothing and recommends shorter lengthscales."""
    # Lengthscales far above baseline r_2 ~ 0.52 -> oversmoothing.
    diag = _envelope([_bo_tick(lengthscales=(3.0, 4.5), mean_pd=0.4)])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec({"model": {"lengthscale_prior": {"median": 0.3}}}),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    a = _find(report, "A")
    assert a.severity == "warn"
    assert a.recommendation is not None
    assert a.recommendation.knob == "optimizer.model.lengthscale_prior.median"
    assert a.recommendation.direction == "decrease"


def test_diagnostic_a_over_exploration_warns_and_recommends_lengthen(
    tmp_path: Path,
) -> None:
    """Diagnostic A warns on over-exploration and recommends longer lengthscales."""
    # Lengthscales far below baseline -> over-exploration.
    diag = _envelope([_bo_tick(lengthscales=(0.05, 0.05))])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    a = _find(report, "A")
    assert a.severity == "warn"
    assert a.recommendation.direction == "increase"


def test_diagnostic_a_healthy_is_ok(tmp_path: Path) -> None:
    """Diagnostic A reports ok for baseline-scale lengthscales."""
    diag = _envelope([_bo_tick(lengthscales=(0.5, 0.5))])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    assert _find(report, "A").severity == "ok"


def test_diagnostic_b_flags_inactive_param(tmp_path: Path) -> None:
    """Diagnostic B flags a parameter with a huge lengthscale as inactive."""
    # dim a with huge lengthscale (> 3 r_d) => inactive; b normal.
    diag = _envelope([_bo_tick(lengthscales=(5.0, 0.5))])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    b = _find(report, "B")
    assert "a" in b.evidence["effectively_inactive_params"]
    assert "b" not in b.evidence["effectively_inactive_params"]
    assert b.recommendation is not None
    assert b.recommendation.knob == "space"


def test_diagnostic_d_conditioning_retries_recommend_jitter(tmp_path: Path) -> None:
    """Diagnostic D recommends more jitter after Cholesky retries."""
    diag = _envelope([_bo_tick(cholesky_retries=2)])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec({"model": {"noise_floor": 1e-4}}),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    dd = _find(report, "D")
    assert dd.severity == "warn"
    assert dd.recommendation.knob == "optimizer.model.cholesky_jitter"
    assert dd.recommendation.direction == "increase"


def test_diagnostic_d_fit_failure_is_critical(tmp_path: Path) -> None:
    """Diagnostic D is critical when the GP fit failed."""
    diag = _envelope([_bo_tick(fit_ok=False, warning="lengthscale read failed: boom")])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    # No lengthscales -> no "last fitted tick"; D still sees fit_ok False.
    dd = _find(report, "D")
    assert dd.severity == "critical"


def test_diagnostic_c_premature_collapse(tmp_path: Path) -> None:
    """Diagnostic C warns on premature posterior-uncertainty collapse."""
    # Acquisition declines, coverage stays poor (mean_pd << r_d), metric flat.
    ticks = [
        _bo_tick(tick_index=1, acq_log=-2.0, mean_pd=0.05),
        _bo_tick(tick_index=2, acq_log=-5.0, mean_pd=0.05),
        _bo_tick(tick_index=3, acq_log=-8.0, mean_pd=0.05),
    ]
    diag = _envelope(ticks)
    registry = {
        "completed_jobs": {
            "j1": {
                "status": "COMPLETED",
                "metric_value": 1.0,
                "submit_time": 1.0,
                "params": {"a": 0.1, "b": 0.1},
            },
            "j2": {
                "status": "COMPLETED",
                "metric_value": 1.0,
                "submit_time": 2.0,
                "params": {"a": 0.11, "b": 0.1},
            },
        }
    }
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry=registry,
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    c = _find(report, "C")
    assert c.severity == "warn"
    assert c.recommendation.knob == "optimizer.model.lengthscale_prior.median"


def test_diagnostic_f_failure_region(tmp_path: Path) -> None:
    """Diagnostic F detects proposals clustering near failed trials."""
    # Proposals cluster near the failed corner (0.9, 0.9).
    ticks = [_bo_tick(tick_index=i, proposed=(0.88, 0.88)) for i in range(1, 6)]
    diag = _envelope(ticks)
    registry = {
        "completed_jobs": {
            "s1": {
                "status": "COMPLETED",
                "metric_value": 1.0,
                "submit_time": 1.0,
                "params": {"a": 0.1, "b": 0.1},
            },
            "f1": {
                "status": "FAILED",
                "metric_value": None,
                "submit_time": 2.0,
                "params": {"a": 0.9, "b": 0.9},
            },
        }
    }
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry=registry,
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    f = _find(report, "F")
    assert f.evidence["n_failed_trials"] == 1
    assert f.evidence["n_successful_trials"] == 1
    assert f.severity == "warn"
    assert f.recommendation.knob == "space"


# ---------------------------------------------------------------------------
# Test 3: graceful degradation
# ---------------------------------------------------------------------------
def test_missing_bo_diagnostics_degrades_gracefully(tmp_path: Path) -> None:
    """A run without bo_diagnostics.json yields a degraded report."""
    d = _write_run(
        tmp_path,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-legacy", "goal": "max"},
    )
    assert load_bo_diagnostics(d) is None
    report = build_bo_health_report(d)
    assert report.degraded is True
    assert report.diagnostics == []
    assert any("bo_diagnostics.json not found" in n for n in report.notes)
    # Text render should not blow up.
    text = render_report_text(report)
    assert "DEGRADED" in text


# ---------------------------------------------------------------------------
# Test 4: BoHealthReport JSON round-trip
# ---------------------------------------------------------------------------
def test_report_json_round_trips(tmp_path: Path) -> None:
    """The report serializes to JSON and reloads with its key fields."""
    diag = _envelope([_bo_tick(lengthscales=(3.0, 4.5))])
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    payload = report.to_dict()
    s = json.dumps(payload)  # must be JSON-serializable
    reloaded = json.loads(s)
    assert reloaded["run_id"] == "opt-test"
    assert reloaded["dim"] == 2
    assert isinstance(reloaded["diagnostics"], list)
    assert len(reloaded["diagnostics"]) == 7  # A-G


# ---------------------------------------------------------------------------
# Test 5: recommendations reference only exposed knobs
# ---------------------------------------------------------------------------
def test_recommendations_use_only_exposed_knobs(tmp_path: Path) -> None:
    """Every recommendation targets an exposed optimizer knob."""
    from smaug.agents.async_simoptagent import (
        AcquisitionConfig,
        ModelConfig,
    )
    import dataclasses

    # Build a fixture that trips several diagnostics.
    ticks = [
        _bo_tick(
            tick_index=1,
            lengthscales=(5.0, 4.5),
            cholesky_retries=1,
            acq_log=-2.0,
            mean_pd=0.05,
        ),
        _bo_tick(tick_index=2, lengthscales=(5.0, 4.5), acq_log=-8.0, mean_pd=0.05),
    ]
    diag = _envelope(ticks)
    registry = {
        "completed_jobs": {
            "j1": {
                "status": "COMPLETED",
                "metric_value": 1.0,
                "submit_time": 1.0,
                "params": {"a": 0.1, "b": 0.1},
            },
        }
    }
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec({"model": {"noise_floor": 1e-4}}),
        registry=registry,
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)

    # Valid knob roots: the optimizer schema fields plus "space".
    acq_fields = {
        f"optimizer.acquisition.{f.name}" for f in dataclasses.fields(AcquisitionConfig)
    }
    model_fields = {f"optimizer.model.{f.name}" for f in dataclasses.fields(ModelConfig)}
    # lengthscale_prior sub-knob is exposed as a nested path.
    allowed = (
        acq_fields
        | model_fields
        | {
            "optimizer.model.lengthscale_prior.median",
            "space",
        }
    )
    for r in report.recommendations:
        assert r.knob in allowed, f"unexpected knob {r.knob}"
        assert r.operation in ("resume", "resume-backend")


# ---------------------------------------------------------------------------
# Test 6: sobol-only run (no BO ticks yet)
# ---------------------------------------------------------------------------
def test_sobol_only_run_headline(tmp_path: Path) -> None:
    """A Sobol-only run is not degraded and says so in the headline."""
    diag = _envelope(
        [
            {
                "tick_index": 0,
                "phase": "sobol",
                "gp": None,
                "acquisition": None,
                "data_geometry": {"y_mean_raw": 1.0, "y_std_raw": 0.0},
            }
        ]
    )
    d = _write_run(
        tmp_path,
        bo_diag=diag,
        run_spec=_run_spec(),
        registry={"completed_jobs": {}},
        status={"run_id": "opt-test"},
    )
    report = build_bo_health_report(d)
    assert report.degraded is False
    assert "Sobol" in report.headline
