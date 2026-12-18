"""Bayesian-optimization health analysis (read path).

This module is the analysis half of the BO health-evaluation capability. It reads
the ``bo_diagnostics.json`` file written iteratively by the orchestrator (plus
``run_spec.json`` and ``job_registry.json``) and computes a structured
:class:`BoHealthReport` consumed by both the ``smaug diagnose`` CLI command and
the ``smaug-bo-health`` agent skill.

Design constraints (see
``dev_plans/bayesopt_health_evaluation_implementation_plan.md``):

- **numpy-only read path.** We never import torch/botorch here: the fitted GP
  state (lengthscales, noise, outputscale) is already persisted in the JSON at
  the moment it existed, so analysis needs no live model. ``scipy`` is used only
  for the closed-form expected-distance yardstick (:func:`expected_unit_cube_distance`).
- **Every diagnostic is an explicit formula** mapped to a concrete, exposed
  ``optimizer:`` knob and a direction to turn it. No black-box scores.
- **Graceful degradation.** A missing ``bo_diagnostics.json`` (legacy or
  aborted-early runs) yields a report that says so and falls back to the
  data-only signals available from ``job_registry.json`` / ``run_spec.json``.

Diagnostics implemented (plan Layer 2):

- A. Expected-distance baseline (lengthscale sanity)
- B. ARD anisotropy (which parameters the optimizer searches)
- C. Posterior-uncertainty collapse vs. healthy convergence
- D. Conditioning / numerical-stability health
- E. Noise-floor appropriateness
- F. Failure-region feedback
- G. Acquisition-optimizer effort adequacy
"""

from __future__ import annotations

import os
import json
import math
from dataclasses import dataclass, field, asdict
from typing import Any

import numpy as np


# ---------------------------------------------------------------------------
# Expected-distance yardstick (diagnostic A baseline)
# ---------------------------------------------------------------------------
def expected_unit_cube_distance(d: int) -> float:
    """Expected Euclidean distance between two i.i.d. uniform points in ``[0,1]^d``.

    Closed-form (via a Laplace-transform integral) for
    ``E||X - Y||_2`` where ``X, Y ~ Uniform([0, 1]^d)``. This is the natural
    yardstick against which fitted ARD lengthscales are judged, because a fitted
    lengthscale is a distance in the *same* normalized units. See plan
    §"The expected-distance baseline" and ``docs/surrogate_model.md``.

    Ported verbatim from ``dev_plans/expected_distance.py``.

    Args:
        d: Dimension of the unit hypercube; must be a positive integer.

    Returns:
        ``E[||X - Y||_2]`` for two independent uniform points in ``[0, 1]^d``.

    Raises:
        ValueError: if ``d`` is not a positive integer.
    """
    if not isinstance(d, int) or d < 1:
        raise ValueError("d must be a positive integer.")

    # Deferred import: scipy is a runtime dependency (pyproject: scipy>=1.16.3)
    # but is only needed for this closed form, not for the rest of the read path.
    from scipy.integrate import quad
    from scipy.special import erf

    def laplace_z(t: float) -> float:
        # E[exp(-t (X_1 - Y_1)^2)]
        #
        # A Taylor series avoids cancellation near t = 0:
        # 1 - t/6 + t^2/30 - t^3/168 + O(t^4)
        if t < 1e-4:
            return 1.0 - t / 6.0 + t * t / 30.0 - t**3 / 168.0

        return (
            math.sqrt(math.pi / t) * erf(math.sqrt(t))
            - (-math.expm1(-t)) / t  # equals (1 - exp(-t)) / t
        )

    def integrand(t: float) -> float:
        if t == 0.0:
            return 0.0

        phi = laplace_z(t)

        # Computes 1 - phi**d stably when phi is close to one.
        one_minus_phi_to_d = -math.expm1(d * math.log(phi))

        return one_minus_phi_to_d / (2.0 * math.sqrt(math.pi) * t**1.5)

    # Splitting near t=1 helps the integrator handle both regimes.
    value_1, _ = quad(integrand, 0.0, 1.0, epsabs=1e-11, epsrel=1e-11)
    value_2, _ = quad(integrand, 1.0, math.inf, epsabs=1e-11, epsrel=1e-11)

    return value_1 + value_2


# ---------------------------------------------------------------------------
# File loading
# ---------------------------------------------------------------------------
def load_bo_diagnostics(run_dir: str) -> dict[str, Any] | None:
    """Read ``bo_diagnostics.json`` from a run directory.

    Args:
        run_dir: Path to the run directory.

    Returns:
        The parsed diagnostics envelope (``version``/``reference``/``ticks``/...)
        or ``None`` if the file is absent or unreadable (signals graceful
        degradation to the caller).
    """
    path = os.path.join(os.path.abspath(run_dir), "bo_diagnostics.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    return data


def _load_json(path: str) -> dict[str, Any] | None:
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------
# Space normalization (tiny; no SMAUG-internal imports)
# ---------------------------------------------------------------------------
def _normalize_params(
    params: dict[str, Any], space: dict[str, Any], param_names: list[str]
) -> list[float] | None:
    """Encode a raw sim-facing param dict to normalized ``[0,1]^d`` coordinates.

    Mirrors the ``_SpaceCodec`` encoding but is standalone (numpy-only read path):
    real/int linear-normalize; categorical maps ``index/(n-1)``. Returns ``None``
    if a parameter is missing or the space spec is malformed.
    """
    coords: list[float] = []
    for name in param_names:
        spec = space.get(name)
        if not isinstance(spec, dict) or name not in params:
            return None
        v = params[name]
        ptype = str(spec.get("type", "real")).lower()
        try:
            if ptype in ("real", "int"):
                low = float(spec["low"])
                high = float(spec["high"])
                if high == low:
                    coords.append(0.0)
                else:
                    coords.append(min(1.0, max(0.0, (float(v) - low) / (high - low))))
            elif ptype == "cat":
                choices = list(spec["choices"])
                n = len(choices)
                idx = choices.index(v)
                coords.append(0.0 if n <= 1 else idx / (n - 1))
            else:
                return None
        except Exception:
            return None
    return coords


# ---------------------------------------------------------------------------
# Report data model
# ---------------------------------------------------------------------------
SEVERITY_ORDER = {"ok": 0, "info": 1, "warn": 2, "critical": 3}


@dataclass
class Recommendation:
    """A concrete, actionable tuning recommendation tied to an exposed knob."""

    knob: str  # e.g. "optimizer.model.lengthscale_prior.median"
    direction: str  # "increase" | "decrease" | "set" | "structural"
    suggested_value: Any = None
    operation: str = "resume"  # the SMAUG operation that enacts it
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict.

        Returns:
            Mapping of field names to JSON-serializable values.
        """
        return asdict(self)


@dataclass
class DiagnosticResult:
    """One diagnostic's outcome: severity, numeric evidence, intuition, fix."""

    id: str  # "A".."G"
    title: str
    severity: str  # "ok" | "info" | "warn" | "critical"
    evidence: dict[str, Any] = field(default_factory=dict)
    intuition: str = ""
    recommendation: Recommendation | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict.

        Returns:
            Mapping of field names to JSON-serializable values.
        """
        d = {
            "id": self.id,
            "title": self.title,
            "severity": self.severity,
            "evidence": self.evidence,
            "intuition": self.intuition,
            "recommendation": (
                self.recommendation.to_dict() if self.recommendation else None
            ),
        }
        return d


@dataclass
class BoHealthReport:
    """Structured BO health report; JSON-serializable via :meth:`to_dict`."""

    run_id: str
    goal: str
    dim: int
    param_names: list[str]
    degraded: bool  # True when bo_diagnostics.json was absent
    headline: str
    diagnostics: list[DiagnosticResult] = field(default_factory=list)
    recommendations: list[Recommendation] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dict.

        Returns:
            Mapping of field names to JSON-serializable values.
        """
        return {
            "run_id": self.run_id,
            "goal": self.goal,
            "dim": self.dim,
            "param_names": self.param_names,
            "degraded": self.degraded,
            "headline": self.headline,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
            "recommendations": [r.to_dict() for r in self.recommendations],
            "notes": list(self.notes),
        }

    def worst_severity(self) -> str:
        """Return the most severe severity level across all diagnostics.

        Returns:
            One of ``"ok"``, ``"info"``, ``"warn"`` or ``"critical"``.
        """
        worst = "ok"
        for d in self.diagnostics:
            if SEVERITY_ORDER.get(d.severity, 0) > SEVERITY_ORDER.get(worst, 0):
                worst = d.severity
        return worst


# ---------------------------------------------------------------------------
# Helpers to pull the last usable BO tick and its trajectory
# ---------------------------------------------------------------------------
def _bo_ticks(diag: dict[str, Any]) -> list[dict[str, Any]]:
    ticks = diag.get("ticks")
    if not isinstance(ticks, list):
        return []
    return [t for t in ticks if isinstance(t, dict) and t.get("phase") == "bo"]


def _last_fitted_tick(bo_ticks: list[dict[str, Any]]) -> dict[str, Any] | None:
    for t in reversed(bo_ticks):
        gp = t.get("gp")
        if isinstance(gp, dict) and gp.get("lengthscales"):
            return t
    return None


def _resolved_optimizer(run_spec: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(run_spec, dict):
        return {}
    opt = run_spec.get("optimizer")
    return opt if isinstance(opt, dict) else {}


def _effective_prior_median(
    optimizer: dict[str, Any], baseline_default_median: float | None
) -> float | None:
    """Best-effort read of the current effective lengthscale prior median.

    The ``lengthscale_prior`` may be specified in the friendly form
    (``median`` as a fraction of range) or the raw form (``loc``/``scale``,
    where ``median = exp(loc)``). If neither is present, the BoTorch default
    median applies.
    """
    model = optimizer.get("model") if isinstance(optimizer, dict) else None
    lp = model.get("lengthscale_prior") if isinstance(model, dict) else None
    if isinstance(lp, dict):
        if lp.get("median") is not None:
            try:
                return float(lp["median"])
            except Exception:
                pass
        if lp.get("loc") is not None:
            try:
                return float(math.exp(float(lp["loc"])))
            except Exception:
                pass
    return baseline_default_median


# ---------------------------------------------------------------------------
# Diagnostics A-G
# ---------------------------------------------------------------------------
def _diagnostic_a_lengthscale_scale(
    tick: dict[str, Any] | None,
    reference: dict[str, Any],
    optimizer: dict[str, Any],
) -> DiagnosticResult:
    """A. Expected-distance baseline (lengthscale sanity)."""
    exp_dist = reference.get("expected_uniform_distance")
    default_median = reference.get("botorch_default_lengthscale_median")
    if tick is None:
        return DiagnosticResult(
            id="A",
            title="Lengthscale scale vs. expected-distance baseline",
            severity="info",
            evidence={"expected_uniform_distance": exp_dist},
            intuition=(
                "No fitted GP tick with lengthscales is available yet (still in "
                "the Sobol/init phase or too few completions). Lengthscale-scale "
                "health cannot be assessed until the GP phase produces a fit."
            ),
        )

    ls = list(tick["gp"]["lengthscales"])
    mean_ls = float(np.mean(ls))
    evidence: dict[str, Any] = {
        "lengthscales": [float(v) for v in ls],
        "mean_lengthscale": mean_ls,
        "expected_uniform_distance": exp_dist,
        "botorch_default_lengthscale_median": default_median,
    }
    if exp_dist:
        evidence["mean_ratio_to_baseline"] = mean_ls / float(exp_dist)
        evidence["per_dim_ratio_to_baseline"] = [v / float(exp_dist) for v in ls]

    # Thresholds relative to the expected-distance baseline r_d.
    # ell >> r_d -> oversmoothing; ell << r_d -> over-exploration.
    severity = "ok"
    recommendation: Recommendation | None = None
    intuition = (
        "A fitted lengthscale is a distance in the same normalized units as the "
        "expected spacing between random points, r_d. If ell >> r_d the model "
        "thinks the objective barely varies across the domain (oversmoothing, "
        "exploitation-heavy, conditioning risk); if ell << r_d it de-correlates "
        "faster than points are spaced (over-exploration, multimodal acquisition)."
    )
    if exp_dist:
        ratio = mean_ls / float(exp_dist)
        eff_median = _effective_prior_median(optimizer, None)
        if ratio > 3.0:
            severity = "warn"
            # Suggest shortening the prior median (as a fraction of range).
            suggested = round(min(0.5, max(0.05, float(exp_dist) * 0.75)), 3)
            recommendation = Recommendation(
                knob="optimizer.model.lengthscale_prior.median",
                direction="decrease",
                suggested_value=suggested,
                operation="resume",
                note=(
                    f"Fitted mean lengthscale {mean_ls:.3g} is {ratio:.1f}x the "
                    f"baseline r_d={float(exp_dist):.3g}: oversmoothing. Shorten "
                    f"the prior median (and set confidence ~2.0 to tighten)."
                    + (
                        f" Current effective median ~{eff_median:.3g}."
                        if eff_median
                        else ""
                    )
                ),
            )
        elif ratio < 0.33:
            severity = "warn"
            suggested = round(min(0.9, max(0.1, float(exp_dist))), 3)
            recommendation = Recommendation(
                knob="optimizer.model.lengthscale_prior.median",
                direction="increase",
                suggested_value=suggested,
                operation="resume",
                note=(
                    f"Fitted mean lengthscale {mean_ls:.3g} is {ratio:.2f}x the "
                    f"baseline r_d={float(exp_dist):.3g}: over-exploration. "
                    f"Lengthen the prior median to smooth more."
                ),
            )
    return DiagnosticResult(
        id="A",
        title="Lengthscale scale vs. expected-distance baseline",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


def _diagnostic_b_anisotropy(
    tick: dict[str, Any] | None,
    reference: dict[str, Any],
    param_names: list[str],
) -> DiagnosticResult:
    """B. ARD anisotropy (which parameters the optimizer is actually searching)."""
    exp_dist = reference.get("expected_uniform_distance")
    if tick is None:
        return DiagnosticResult(
            id="B",
            title="ARD anisotropy (per-parameter sensitivity)",
            severity="info",
            evidence={},
            intuition=(
                "No fitted GP tick available yet; per-parameter sensitivity "
                "(ARD lengthscales) cannot be assessed until the GP phase fits."
            ),
        )
    ls = [float(v) for v in tick["gp"]["lengthscales"]]
    names = (
        param_names
        if len(param_names) == len(ls)
        else [f"dim{i}" for i in range(len(ls))]
    )
    per_dim = {names[i]: ls[i] for i in range(len(ls))}
    lo = min(ls)
    hi = max(ls)
    anisotropy = (hi / lo) if lo > 0 else float("inf")

    c = 3.0
    inactive = []
    if exp_dist:
        inactive = [names[i] for i, v in enumerate(ls) if v > c * float(exp_dist)]

    evidence = {
        "per_dim_lengthscale": per_dim,
        "anisotropy_ratio": anisotropy,
        "inactive_threshold": (c * float(exp_dist)) if exp_dist else None,
        "effectively_inactive_params": inactive,
    }
    intuition = (
        "ARD gives each parameter its own lengthscale. A parameter with a huge "
        "fitted lengthscale is one the GP has decided barely matters, so qLogNEI "
        "stops varying it. That is either a true insight (fix/drop it) or a "
        "symptom of too little signal in that dimension (widen its bound)."
    )
    severity = "ok"
    recommendation: Recommendation | None = None
    if inactive:
        severity = "info"
        recommendation = Recommendation(
            knob="space",
            direction="structural",
            suggested_value=inactive,
            operation="resume",
            note=(
                f"Parameter(s) {inactive} appear effectively inactive "
                f"(lengthscale > {c:.0f}x r_d). Consider fixing them (low==high) "
                f"to spend budget elsewhere, or widening their bounds if the "
                f"explored sub-range was too narrow to show a response."
            ),
        )
    return DiagnosticResult(
        id="B",
        title="ARD anisotropy (per-parameter sensitivity)",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


def _diagnostic_c_collapse(
    bo_ticks: list[dict[str, Any]],
    reference: dict[str, Any],
    best_trace: list[float],
    optimizer: dict[str, Any],
) -> DiagnosticResult:
    """C. Posterior-uncertainty collapse vs. healthy convergence."""
    exp_dist = reference.get("expected_uniform_distance")
    # Acquisition trajectory (log_value preferred; it is what qLogNEI returns).
    acq_traj: list[float] = []
    for t in bo_ticks:
        acq = t.get("acquisition")
        if isinstance(acq, dict):
            v = acq.get("log_value")
            if v is None:
                v = acq.get("value")
            if isinstance(v, (int, float)) and math.isfinite(v):
                acq_traj.append(float(v))

    # Coverage: mean pairwise distance of the most recent fitted tick vs r_d.
    last = _last_fitted_tick(bo_ticks)
    mean_pd = None
    if last is not None:
        geom = last.get("data_geometry")
        if isinstance(geom, dict):
            mean_pd = geom.get("mean_pairwise_dist01")

    evidence: dict[str, Any] = {
        "n_bo_ticks_with_acq": len(acq_traj),
        "acq_first": acq_traj[0] if acq_traj else None,
        "acq_last": acq_traj[-1] if acq_traj else None,
        "mean_pairwise_dist01": mean_pd,
        "expected_uniform_distance": exp_dist,
    }
    if len(best_trace) >= 2:
        evidence["metric_first"] = best_trace[0]
        evidence["metric_last"] = best_trace[-1]

    intuition = (
        "qLogNEI's exploration term scales with the posterior std s(x). A healthy "
        "converging run shows the acquisition value declining as improvement "
        "opportunities shrink. If the acquisition goes quiet early WHILE the space "
        "is still poorly covered (clustered data + large lengthscales), s(x) "
        "collapsed prematurely: the optimizer stopped exploring before it had "
        "reason to."
    )

    # Decide health.
    acq_declining = len(acq_traj) >= 3 and acq_traj[-1] < acq_traj[0]
    metric_improving = len(best_trace) >= 2 and best_trace[-1] > best_trace[0] + 1e-12
    clustered = (
        mean_pd is not None and exp_dist and float(mean_pd) < 0.5 * float(exp_dist)
    )

    severity = "ok"
    recommendation: Recommendation | None = None
    if acq_declining and clustered and not metric_improving:
        severity = "warn"
        suggested = (
            round(min(0.5, max(0.05, float(exp_dist) * 0.5)), 3) if exp_dist else 0.2
        )
        recommendation = Recommendation(
            knob="optimizer.model.lengthscale_prior.median",
            direction="decrease",
            suggested_value=suggested,
            operation="resume",
            note=(
                "Acquisition declined while coverage stayed low (mean pairwise "
                f"distance {mean_pd:.3g} << r_d {float(exp_dist):.3g}) and the "
                "metric did not improve: premature uncertainty collapse. Shorten "
                "the lengthscale prior for more exploration, and/or raise "
                "init_batch_size / total_evals for more coverage."
            ),
        )
    elif acq_declining and metric_improving:
        severity = "ok"
        intuition += (
            " Here acquisition declined while the metric improved: healthy exploitation."
        )
    return DiagnosticResult(
        id="C",
        title="Posterior-uncertainty collapse vs. healthy convergence",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


def _diagnostic_d_conditioning(
    bo_ticks: list[dict[str, Any]],
    optimizer: dict[str, Any],
) -> DiagnosticResult:
    """D. Conditioning / numerical-stability health."""
    n_fit_fail = 0
    n_retries = 0
    warnings: list[str] = []
    noise_floor = None
    model = optimizer.get("model") if isinstance(optimizer, dict) else None
    if isinstance(model, dict):
        noise_floor = model.get("noise_floor")

    pinned_floor = 0
    for t in bo_ticks:
        gp = t.get("gp")
        if not isinstance(gp, dict):
            continue
        if gp.get("fit_ok") is False:
            n_fit_fail += 1
            if gp.get("warning"):
                warnings.append(str(gp["warning"]))
        retries = gp.get("cholesky_retries_used")
        if isinstance(retries, (int, float)) and retries > 0:
            n_retries += 1
        noise = gp.get("noise")
        if (
            isinstance(noise, (int, float))
            and isinstance(noise_floor, (int, float))
            and noise_floor > 0
            and abs(float(noise) - float(noise_floor)) <= 1e-9
        ):
            pinned_floor += 1

    evidence = {
        "n_ticks": len(bo_ticks),
        "n_fit_failures": n_fit_fail,
        "n_ticks_with_cholesky_retries": n_retries,
        "n_ticks_noise_pinned_at_floor": pinned_floor,
        "configured_noise_floor": noise_floor,
        "sample_warnings": warnings[:3],
    }
    intuition = (
        "Clustered points combined with large lengthscales make kernel rows "
        "nearly identical, so the Cholesky factorization becomes ill-conditioned "
        "('not p.d.'). This is a NUMERICAL problem, not a modeling one: raise the "
        "cholesky_jitter first. Raising noise_floor to 'fix' conditioning is a "
        "common mistake -- it changes the model (smooths the posterior) rather "
        "than just stabilizing the solve."
    )
    severity = "ok"
    recommendation: Recommendation | None = None
    if n_fit_fail > 0 or n_retries > 0:
        severity = "warn" if n_fit_fail == 0 else "critical"
        recommendation = Recommendation(
            knob="optimizer.model.cholesky_jitter",
            direction="increase",
            suggested_value=None,
            operation="resume",
            note=(
                f"{n_retries} tick(s) needed Cholesky retries and {n_fit_fail} "
                "fit(s) failed. Raise cholesky_jitter (and/or cholesky_max_tries) "
                "FIRST. Only touch noise_floor if the objective is genuinely noisy."
            ),
        )
    return DiagnosticResult(
        id="D",
        title="Conditioning / numerical-stability health",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


def _diagnostic_e_noise_floor(
    last_tick: dict[str, Any] | None,
    optimizer: dict[str, Any],
    sorted_metrics_desc: list[float],
) -> DiagnosticResult:
    """E. Noise-floor appropriateness (precision near the optimum)."""
    model = optimizer.get("model") if isinstance(optimizer, dict) else None
    noise_floor = model.get("noise_floor") if isinstance(model, dict) else None

    y_std_raw = None
    if last_tick is not None:
        geom = last_tick.get("data_geometry")
        if isinstance(geom, dict):
            y_std_raw = geom.get("y_std_raw")

    # Standardized gap between best and runner-up (Y is standardized in the GP).
    std_gap = None
    raw_gap = None
    if len(sorted_metrics_desc) >= 2 and y_std_raw:
        raw_gap = abs(sorted_metrics_desc[0] - sorted_metrics_desc[1])
        if float(y_std_raw) > 0:
            std_gap = raw_gap / float(y_std_raw)

    evidence = {
        "configured_noise_floor": noise_floor,
        "y_std_raw": y_std_raw,
        "best_minus_runnerup_raw": raw_gap,
        "best_minus_runnerup_standardized": std_gap,
    }
    intuition = (
        "Because Y is standardized, noise_floor is in units of the metric's std. "
        "A non-zero floor makes the GP a smoother; near the optimum it shrinks the "
        "posterior mean toward neighbors, so two genuinely-different good points "
        "look the same. If the standardized gap between the best and runner-up is "
        "at or below sqrt(noise_floor), the floor may be smoothing away real "
        "differences."
    )
    severity = "ok"
    recommendation: Recommendation | None = None
    if (
        std_gap is not None
        and isinstance(noise_floor, (int, float))
        and noise_floor > 0
        and std_gap <= math.sqrt(float(noise_floor))
    ):
        severity = "info"
        recommendation = Recommendation(
            knob="optimizer.model.noise_floor",
            direction="decrease",
            suggested_value=None,
            operation="resume",
            note=(
                f"Standardized best-vs-runner-up gap {std_gap:.3g} <= "
                f"sqrt(noise_floor) {math.sqrt(float(noise_floor)):.3g}. For a "
                "near-deterministic simulation resolving fine differences, lower "
                "noise_floor. (Do NOT switch acquisition.)"
            ),
        )
    return DiagnosticResult(
        id="E",
        title="Noise-floor appropriateness (precision near the optimum)",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


def _diagnostic_f_failure_region(
    bo_ticks: list[dict[str, Any]],
    registry: dict[str, Any] | None,
    space: dict[str, Any],
    param_names: list[str],
) -> DiagnosticResult:
    """F. Failure-region feedback (proposals landing near known failures)."""
    failure_statuses = {
        "FAILED",
        "SETUP_FAIL",
        "SUBMIT_FAIL",
        "SIMULATION_FAIL",
        "METRIC_FAIL",
    }
    failed_coords: list[list[float]] = []
    success_coords: list[list[float]] = []
    if isinstance(registry, dict) and isinstance(space, dict):
        jobs: list[dict[str, Any]] = []
        for bucket in ("active_jobs", "completed_jobs"):
            b = registry.get(bucket)
            if isinstance(b, dict):
                jobs.extend(v for v in b.values() if isinstance(v, dict))
        for j in jobs:
            params = j.get("params")
            if not isinstance(params, dict):
                continue
            coord = _normalize_params(params, space, param_names)
            if coord is None:
                continue
            status = str(j.get("status", "")).upper()
            metric = j.get("metric_value")
            is_success = status == "COMPLETED" and isinstance(metric, (int, float))
            is_failure = status in failure_statuses or (
                status == "COMPLETED" and metric is None
            )
            if is_success:
                success_coords.append(coord)
            elif is_failure:
                failed_coords.append(coord)

    evidence: dict[str, Any] = {
        "n_failed_trials": len(failed_coords),
        "n_successful_trials": len(success_coords),
    }
    intuition = (
        "The objective GP is fit only on successful trials; there is no "
        "feasibility model yet. Without one, the acquisition can be repeatedly "
        "drawn into regions the workflow cannot complete. This diagnostic counts "
        "how often recent proposals land nearer a known failure than a known "
        "success."
    )

    severity = "ok"
    recommendation: Recommendation | None = None
    if failed_coords and success_coords:
        fail_arr = np.asarray(failed_coords, dtype=float)
        succ_arr = np.asarray(success_coords, dtype=float)
        n_near_fail = 0
        n_props = 0
        recent = bo_ticks[-min(len(bo_ticks), 10) :]
        for t in recent:
            acq = t.get("acquisition")
            if not isinstance(acq, dict):
                continue
            px = acq.get("proposed_x01")
            if not isinstance(px, list) or len(px) != fail_arr.shape[1]:
                continue
            p = np.asarray(px, dtype=float)
            d_fail = float(np.min(np.sqrt(((fail_arr - p) ** 2).sum(axis=1))))
            d_succ = float(np.min(np.sqrt(((succ_arr - p) ** 2).sum(axis=1))))
            n_props += 1
            if d_fail < d_succ:
                n_near_fail += 1
        evidence["recent_proposals_examined"] = n_props
        evidence["recent_proposals_nearest_to_failure"] = n_near_fail
        if n_props > 0:
            frac = n_near_fail / n_props
            evidence["fraction_nearest_failure"] = frac
            if frac >= 0.4:
                severity = "warn"
                recommendation = Recommendation(
                    knob="space",
                    direction="structural",
                    suggested_value=None,
                    operation="resume",
                    note=(
                        f"{n_near_fail}/{n_props} recent proposals were nearer a "
                        "failed trial than a successful one. Short-term: narrow the "
                        "offending bound on resume to exclude the failing region. "
                        "Principled fix: unknown binary constraints (feasibility "
                        "model) -- see "
                        "unknown_binary_constraints_implementation_brief.md."
                    ),
                )
    return DiagnosticResult(
        id="F",
        title="Failure-region feedback",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


def _diagnostic_g_acqf_effort(
    bo_ticks: list[dict[str, Any]],
    reference: dict[str, Any],
    optimizer: dict[str, Any],
) -> DiagnosticResult:
    """G. Acquisition-optimizer effort adequacy (soft heuristic)."""
    exp_dist = reference.get("expected_uniform_distance")
    last = _last_fitted_tick(bo_ticks)
    short_ls = False
    mean_ls = None
    if last is not None and exp_dist:
        ls = [float(v) for v in last["gp"]["lengthscales"]]
        mean_ls = float(np.mean(ls))
        short_ls = mean_ls < 0.33 * float(exp_dist)

    # Near-duplicate proposals: small nn_dist_of_proposal repeated.
    small_nn = 0
    n_checked = 0
    for t in bo_ticks[-min(len(bo_ticks), 10) :]:
        geom = t.get("data_geometry")
        if isinstance(geom, dict) and geom.get("nn_dist_of_proposal") is not None:
            n_checked += 1
            if float(geom["nn_dist_of_proposal"]) < 0.02:
                small_nn += 1

    acq_cfg = optimizer.get("acquisition") if isinstance(optimizer, dict) else None
    num_restarts = acq_cfg.get("num_restarts") if isinstance(acq_cfg, dict) else None
    raw_samples = acq_cfg.get("raw_samples") if isinstance(acq_cfg, dict) else None

    evidence = {
        "mean_lengthscale": mean_ls,
        "short_lengthscales": short_ls,
        "recent_proposals_checked": n_checked,
        "recent_near_duplicate_proposals": small_nn,
        "current_num_restarts": num_restarts,
        "current_raw_samples": raw_samples,
    }
    intuition = (
        "Short fitted lengthscales make the acquisition surface bumpy/multimodal. "
        "With too few restarts, optimize_acqf can settle on poor local maxima, "
        "showing up as erratic acquisition values and near-duplicate proposals. "
        "This is lower-leverage than fixing the lengthscale itself -- treat it as "
        "secondary."
    )
    severity = "ok"
    recommendation: Recommendation | None = None
    if short_ls and n_checked > 0 and small_nn >= max(2, n_checked // 2):
        severity = "info"
        recommendation = Recommendation(
            knob="optimizer.acquisition.num_restarts",
            direction="increase",
            suggested_value=None,
            operation="resume",
            note=(
                "Short lengthscales (bumpy acquisition) plus repeated near-"
                "duplicate proposals suggest the acquisition solver may be under-"
                "resourced. Raise num_restarts and raw_samples. Note: fixing the "
                "lengthscale prior (diagnostic A) is higher-leverage."
            ),
        )
    return DiagnosticResult(
        id="G",
        title="Acquisition-optimizer effort adequacy",
        severity=severity,
        evidence=evidence,
        intuition=intuition,
        recommendation=recommendation,
    )


# ---------------------------------------------------------------------------
# Best-so-far trace (from job_registry.json), goal-aware
# ---------------------------------------------------------------------------
def _best_so_far_trace(
    registry: dict[str, Any] | None, goal: str
) -> tuple[list[float], list[float]]:
    """Return (best_so_far_trace, sorted_successful_metrics_best_first)."""
    if not isinstance(registry, dict):
        return [], []
    jobs: list[dict[str, Any]] = []
    for bucket in ("active_jobs", "completed_jobs"):
        b = registry.get(bucket)
        if isinstance(b, dict):
            jobs.extend(v for v in b.values() if isinstance(v, dict))
    rows = []
    for j in jobs:
        if str(j.get("status", "")).upper() != "COMPLETED":
            continue
        m = j.get("metric_value")
        if not isinstance(m, (int, float)) or not math.isfinite(m):
            continue
        st = j.get("submit_time")
        rows.append((float(st) if isinstance(st, (int, float)) else 0.0, float(m)))
    rows.sort(key=lambda r: r[0])
    metrics = [m for _, m in rows]
    if not metrics:
        return [], []

    maximize = str(goal).lower() != "min"
    # Best-so-far, normalized so "improving" always means increasing.
    trace: list[float] = []
    best = None
    for m in metrics:
        signed = m if maximize else -m
        best = signed if best is None else max(best, signed)
        trace.append(best)
    sorted_desc = sorted(metrics, reverse=maximize)
    return trace, sorted_desc


# ---------------------------------------------------------------------------
# Top-level entry point
# ---------------------------------------------------------------------------
def build_bo_health_report(run_dir: str) -> BoHealthReport:
    """Read a run directory and compute a structured :class:`BoHealthReport`.

    Prefers ``bo_diagnostics.json`` (GP-aware). If it is absent, returns a
    degraded report (``degraded=True``) computed from ``job_registry.json`` /
    ``run_spec.json`` only, with an explicit caveat.

    Args:
        run_dir: Path to the run directory.

    Returns:
        A :class:`BoHealthReport`.
    """
    run_dir = os.path.abspath(run_dir)
    diag = load_bo_diagnostics(run_dir)
    run_spec = _load_json(os.path.join(run_dir, "run_spec.json"))
    registry = _load_json(os.path.join(run_dir, "job_registry.json"))
    status = _load_json(os.path.join(run_dir, "status.json"))

    optimizer = _resolved_optimizer(run_spec)
    space = run_spec.get("space") if isinstance(run_spec, dict) else {}
    space = space if isinstance(space, dict) else {}

    # Run identity.
    run_id = ""
    goal = "max"
    if isinstance(diag, dict):
        run_id = str(diag.get("run_id", ""))
        goal = str(diag.get("goal", "max"))
    if not run_id and isinstance(status, dict):
        run_id = str(status.get("run_id", ""))
    if isinstance(status, dict) and status.get("goal"):
        goal = str(status.get("goal"))
    elif isinstance(run_spec, dict) and run_spec.get("goal"):
        goal = str(run_spec.get("goal"))

    # Dim / param names.
    param_names: list[str] = []
    dim = 0
    if isinstance(diag, dict) and isinstance(diag.get("param_names"), list):
        param_names = [str(x) for x in diag["param_names"]]
        dim = int(diag.get("dim", len(param_names)))
    elif space:
        param_names = sorted(space.keys())
        dim = len(param_names)

    best_trace, sorted_metrics = _best_so_far_trace(registry, goal)

    # -------- Degraded path (no bo_diagnostics.json) --------
    if diag is None:
        notes = [
            "bo_diagnostics.json not found: this run predates BO diagnostics or "
            "was aborted before the GP phase. GP-aware health (lengthscales, "
            "posterior collapse, conditioning) cannot be assessed. Falling back "
            "to data-only signals; for GP-aware health, resume the run so it "
            "emits diagnostics.",
        ]
        return BoHealthReport(
            run_id=run_id,
            goal=goal,
            dim=dim,
            param_names=param_names,
            degraded=True,
            headline=(
                "BO diagnostics unavailable (degraded, data-only). "
                "Resume to enable GP-aware health analysis."
            ),
            diagnostics=[],
            recommendations=[],
            notes=notes,
        )

    reference = diag.get("reference")
    reference = reference if isinstance(reference, dict) else {}
    bo_ticks = _bo_ticks(diag)
    last_fitted = _last_fitted_tick(bo_ticks)

    diagnostics = [
        _diagnostic_a_lengthscale_scale(last_fitted, reference, optimizer),
        _diagnostic_b_anisotropy(last_fitted, reference, param_names),
        _diagnostic_c_collapse(bo_ticks, reference, best_trace, optimizer),
        _diagnostic_d_conditioning(bo_ticks, optimizer),
        _diagnostic_e_noise_floor(last_fitted, optimizer, sorted_metrics),
        _diagnostic_f_failure_region(bo_ticks, registry, space, param_names),
        _diagnostic_g_acqf_effort(bo_ticks, reference, optimizer),
    ]

    # Prioritized recommendations: severity desc, then diagnostic order.
    ranked = sorted(
        [d for d in diagnostics if d.recommendation is not None],
        key=lambda d: (-SEVERITY_ORDER.get(d.severity, 0), d.id),
    )
    recommendations = [d.recommendation for d in ranked if d.recommendation]

    # Headline.
    worst = "ok"
    for d in diagnostics:
        if SEVERITY_ORDER.get(d.severity, 0) > SEVERITY_ORDER.get(worst, 0):
            worst = d.severity
    if not bo_ticks:
        headline = "Still in the Sobol/init phase: no GP fits yet to evaluate."
    elif worst == "ok":
        headline = "BO health looks good: no issues flagged across diagnostics A-G."
    else:
        top = ranked[0] if ranked else None
        if top and top.recommendation:
            headline = (
                f"{worst.upper()}: {top.title} (diagnostic {top.id}). "
                f"Top action: {top.recommendation.direction} "
                f"{top.recommendation.knob}."
            )
        else:
            headline = f"{worst.upper()}: see diagnostics for detail."

    return BoHealthReport(
        run_id=run_id,
        goal=goal,
        dim=dim,
        param_names=param_names,
        degraded=False,
        headline=headline,
        diagnostics=diagnostics,
        recommendations=recommendations,
        notes=[],
    )


# ---------------------------------------------------------------------------
# Text rendering (for `smaug diagnose` default output)
# ---------------------------------------------------------------------------
def render_report_text(report: BoHealthReport) -> str:
    """Render a :class:`BoHealthReport` as human-readable text."""
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append(f"BO Health Report — run {report.run_id or '(unknown)'}")
    lines.append("=" * 72)
    lines.append(f"goal={report.goal}  dim={report.dim}  params={report.param_names}")
    lines.append("")
    lines.append(f"HEADLINE: {report.headline}")
    lines.append("")

    if report.degraded:
        lines.append("[DEGRADED] " + " ".join(report.notes))
        return "\n".join(lines)

    lines.append("Diagnostics")
    lines.append("-" * 72)
    for d in report.diagnostics:
        lines.append(f"[{d.severity.upper():8}] {d.id}. {d.title}")
        if d.intuition:
            lines.append(f"    why: {d.intuition}")
        if d.evidence:
            ev = ", ".join(
                f"{k}={_fmt(v)}" for k, v in d.evidence.items() if v is not None
            )
            if ev:
                lines.append(f"    evidence: {ev}")
        if d.recommendation:
            r = d.recommendation
            sv = f" -> {r.suggested_value}" if r.suggested_value is not None else ""
            lines.append(f"    fix: {r.direction} {r.knob}{sv} (via {r.operation})")
            if r.note:
                lines.append(f"         {r.note}")
        lines.append("")

    if report.recommendations:
        lines.append("Prioritized recommendations")
        lines.append("-" * 72)
        for i, r in enumerate(report.recommendations, 1):
            sv = f" -> {r.suggested_value}" if r.suggested_value is not None else ""
            lines.append(f"  {i}. {r.direction} {r.knob}{sv} (via {r.operation})")
            if r.note:
                lines.append(f"     {r.note}")
    else:
        lines.append("No changes recommended.")

    return "\n".join(lines)


def _fmt(v: object) -> str:
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, list):
        return "[" + ", ".join(_fmt(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_fmt(x)}" for k, x in v.items()) + "}"
    return str(v)
