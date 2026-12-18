"""Tests for the run-spec ``optimizer:`` block and its wiring into the BO loop.

These cover the two tied-together developments:

1. Exposing BoTorch/GPyTorch/Sobol hyperparameters via a nested ``optimizer:``
   block (``OptimizerConfig`` + ``AcquisitionConfig`` / ``ModelConfig`` /
   ``SobolConfig``), and
2. The exploration/exploitation control via the GP lengthscale prior
   (``LengthscalePriorConfig``) on the fixed RBF + qLogNEI pipeline.

The emphasis is on:
- defaults reproducing the previously-hardcoded behavior exactly,
- validation rejecting bad inputs with actionable errors,
- custom values propagating into ``_fit_model`` / ``_propose_one`` / Sobol,
- the friendly<->raw lengthscale-prior mapping, and
- nested resume-merge behavior.
"""

import logging
import math
from typing import cast

import pytest
import torch

from smaug.agents.async_simoptagent import (
    AcquisitionConfig,
    AsyncSimOptAgent,
    LengthscalePriorConfig,
    ModelConfig,
    OptimizerConfig,
    SobolConfig,
    SpaceChangePolicy,
)


# ---------------------------------------------------------------------------
# Defaults reproduce the previously-hardcoded values
# ---------------------------------------------------------------------------
def test_from_dict_none_and_empty_yield_defaults() -> None:
    """None and empty dicts yield the legacy hardcoded defaults."""
    for arg in (None, {}):
        cfg = OptimizerConfig.from_dict(arg)
        # Acquisition (previously hardcoded in _propose_one)
        assert cfg.acquisition.num_restarts == 20
        assert cfg.acquisition.raw_samples == 512
        assert cfg.acquisition.batch_limit == 5
        assert cfg.acquisition.maxiter == 250
        assert cfg.acquisition.mc_samples is None
        assert cfg.acquisition.prune_baseline is True
        assert cfg.acquisition.cache_root is True
        # Model (previously hardcoded in _fit_model)
        assert cfg.model.noise_floor == 1e-4
        assert cfg.model.initial_noise == 1e-3
        assert cfg.model.cholesky_jitter == 1e-4
        assert cfg.model.cholesky_max_tries == 8
        # Lengthscale prior: all None -> inherit BoTorch default
        assert cfg.model.lengthscale_prior.is_configured() is False
        assert cfg.model.lengthscale_prior.resolve() is None
        # Sobol (previously hardcoded in the orchestrator)
        assert cfg.sobol.scramble is True
        assert cfg.sobol.seed is None


def test_to_dict_round_trips_through_from_dict() -> None:
    """to_dict output round-trips through from_dict unchanged."""
    cfg = OptimizerConfig.from_dict(
        {
            "acquisition": {"num_restarts": 7, "mc_samples": 128},
            "model": {
                "noise_floor": 1e-3,
                "lengthscale_prior": {"median": 0.25, "confidence": 2.0},
            },
            "sobol": {"scramble": False, "seed": 42},
        }
    )
    round_tripped = OptimizerConfig.from_dict(cfg.to_dict())
    assert round_tripped == cfg


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "block, msg_fragment",
    [
        ({"acquisition": {"num_restarts": 0}}, "num_restarts"),
        ({"acquisition": {"num_restarts": -3}}, "num_restarts"),
        ({"acquisition": {"raw_samples": 1.5}}, "raw_samples"),
        ({"acquisition": {"mc_samples": 100}}, "power of two"),
        ({"acquisition": {"prune_baseline": "yes"}}, "prune_baseline"),
        ({"model": {"noise_floor": 0}}, "noise_floor"),
        ({"model": {"noise_floor": -1e-4}}, "noise_floor"),
        ({"model": {"cholesky_max_tries": 0}}, "cholesky_max_tries"),
        ({"sobol": {"seed": -1}}, "seed"),
        ({"sobol": {"scramble": 1}}, "scramble"),
        ({"acquisition": {"bogus": 1}}, "Unknown key"),
        ({"model": {"bogus": 1}}, "Unknown key"),
        ({"bogus": 1}, "Unknown key"),
    ],
)
def test_validation_rejects_bad_inputs(
    block: dict[str, object], msg_fragment: str
) -> None:
    """Invalid optimizer blocks raise ValueError naming the offending key."""
    with pytest.raises(ValueError) as ei:
        OptimizerConfig.from_dict(block)
    assert msg_fragment in str(ei.value)


def test_mc_samples_power_of_two_accepted() -> None:
    """A power-of-two mc_samples value is accepted."""
    cfg = OptimizerConfig.from_dict({"acquisition": {"mc_samples": 256}})
    assert cfg.acquisition.mc_samples == 256


def test_covar_kernel_is_rejected() -> None:
    """The removed covar_kernel key is rejected as invalid."""
    # The kernel is fixed at RBF; the never-shipped covar_kernel enum must error.
    with pytest.raises(ValueError) as ei:
        OptimizerConfig.from_dict({"model": {"covar_kernel": "matern52"}})
    assert "covar_kernel" in str(ei.value)


# ---------------------------------------------------------------------------
# Lengthscale prior: friendly vs raw
# ---------------------------------------------------------------------------
def test_lengthscale_prior_friendly_mapping_is_pinned() -> None:
    """Friendly median/confidence maps to the pinned loc/scale values."""
    # loc = ln(median); scale = default_scale / confidence
    cfg = LengthscalePriorConfig.from_dict({"median": 0.5, "confidence": 3.0})
    loc, scale = cfg.resolve()
    assert loc == pytest.approx(math.log(0.5))
    assert scale == pytest.approx(math.sqrt(3.0) / 3.0)


def test_lengthscale_prior_friendly_median_only() -> None:
    """A median alone uses the default scale."""
    cfg = LengthscalePriorConfig.from_dict({"median": 0.2})
    loc, scale = cfg.resolve()
    assert loc == pytest.approx(math.log(0.2))
    assert scale == pytest.approx(math.sqrt(3.0))  # default scale when no confidence


def test_lengthscale_prior_raw_form_used_directly() -> None:
    """Raw loc/scale values are used as given."""
    cfg = LengthscalePriorConfig.from_dict({"loc": 1.9635, "scale": 1.7321})
    loc, scale = cfg.resolve()
    assert loc == pytest.approx(1.9635)
    assert scale == pytest.approx(1.7321)


def test_lengthscale_prior_mixing_friendly_and_raw_errors() -> None:
    """Mixing friendly and raw prior forms raises ValueError."""
    with pytest.raises(ValueError) as ei:
        LengthscalePriorConfig.from_dict({"median": 0.3, "loc": 1.0})
    assert "cannot mix" in str(ei.value)


@pytest.mark.parametrize(
    "bad", [{"median": 0}, {"median": -0.1}, {"confidence": 0}, {"scale": -1}]
)
def test_lengthscale_prior_rejects_non_positive(bad: dict[str, float]) -> None:
    """Non-positive median, confidence, or scale values are rejected."""
    with pytest.raises(ValueError):
        LengthscalePriorConfig.from_dict(bad)


def test_lengthscale_prior_warns_when_median_gt_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A median above one logs a warning."""
    with caplog.at_level(logging.WARNING):
        cfg = LengthscalePriorConfig.from_dict({"median": 1.5})
    assert cfg.median == 1.5
    assert any("median" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# Resume nested merge
# ---------------------------------------------------------------------------
def _bare_opt_agent() -> AsyncSimOptAgent:
    opt = AsyncSimOptAgent.__new__(AsyncSimOptAgent)
    opt.logger = logging.getLogger("test_optimizer_config")
    return opt


def test_merge_run_specs_deep_merges_optimizer_block() -> None:
    """Resume merging deep-merges the nested optimizer block."""
    opt = _bare_opt_agent()
    base = {
        "setup_tool_name": "setup",
        "space": {"a": {"type": "real", "low": 0.0, "high": 1.0}},
        "optimizer": {
            "acquisition": {"num_restarts": 20, "raw_samples": 512},
            "model": {
                "noise_floor": 1e-4,
                "lengthscale_prior": {"median": 0.5, "confidence": 1.0},
            },
            "sobol": {"scramble": True, "seed": None},
        },
    }
    override = {
        "optimizer": {
            # Override just one deep sub-key; everything else must be preserved.
            "model": {"lengthscale_prior": {"median": 0.2}},
        }
    }
    merged = opt.merge_run_specs(base, override, SpaceChangePolicy())
    mopt = merged["optimizer"]
    # Preserved base sub-keys:
    assert mopt["acquisition"]["num_restarts"] == 20
    assert mopt["acquisition"]["raw_samples"] == 512
    assert mopt["model"]["noise_floor"] == 1e-4
    assert mopt["model"]["lengthscale_prior"]["confidence"] == 1.0
    assert mopt["sobol"]["scramble"] is True
    # Overridden deep sub-key:
    assert mopt["model"]["lengthscale_prior"]["median"] == 0.2


def test_merge_run_specs_no_optimizer_override_preserves_base() -> None:
    """Without an optimizer override the base block is preserved."""
    opt = _bare_opt_agent()
    base = {
        "setup_tool_name": "setup",
        "space": {"a": {"type": "real", "low": 0.0, "high": 1.0}},
        "optimizer": {"acquisition": {"num_restarts": 33}},
    }
    merged = opt.merge_run_specs(base, {}, SpaceChangePolicy())
    assert merged["optimizer"]["acquisition"]["num_restarts"] == 33


# ---------------------------------------------------------------------------
# Propagation into _fit_model and _propose_one
# ---------------------------------------------------------------------------
def _train_data(n: int = 6, d: int = 2) -> tuple[torch.Tensor, torch.Tensor]:
    """Build small standardized double-precision training data.

    Args:
        n: Number of training points.
        d: Input dimensionality.

    Returns:
        Tuple of inputs of shape (n, d) and standardized targets of shape (n, 1).
    """
    torch.manual_seed(0)
    X = torch.rand(n, d, dtype=torch.double)
    y = X.sum(dim=-1, keepdim=True) + 0.01 * torch.randn(n, 1, dtype=torch.double)
    # standardize like _build_train_data does
    y = (y - y.mean()) / (y.std() + 1e-9)
    return X, y


def test_fit_model_default_attaches_no_lengthscale_prior_override() -> None:
    """Absent lengthscale_prior leaves BoTorch's dimension-scaled default prior.

    The default is LogNormal with loc = sqrt(2) + 0.5*ln(d).
    """
    opt = _bare_opt_agent()
    X, y = _train_data(d=3)
    model = opt._fit_model(ModelConfig(), X, y)
    # Kernel stays a bare RBFKernel (SingleTaskGP default in botorch 0.18.x).
    assert type(model.covar_module).__name__ == "RBFKernel"
    prior = model.covar_module.lengthscale_prior
    assert type(prior).__name__ == "LogNormalPrior"
    expected_loc = math.sqrt(2.0) + 0.5 * math.log(3)
    assert float(prior.loc) == pytest.approx(expected_loc, rel=1e-4)


def test_fit_model_applies_configured_lengthscale_prior() -> None:
    """_fit_model applies a configured lengthscale prior."""
    opt = _bare_opt_agent()
    X, y = _train_data(d=2)
    mc = ModelConfig(lengthscale_prior=LengthscalePriorConfig(loc=0.5, scale=0.75))
    model = opt._fit_model(mc, X, y)
    prior = model.covar_module.lengthscale_prior
    assert float(prior.loc) == pytest.approx(0.5)
    assert float(prior.scale) == pytest.approx(0.75)


def test_fit_model_applies_noise_floor() -> None:
    """_fit_model applies the configured noise floor."""
    opt = _bare_opt_agent()
    X, y = _train_data()
    mc = ModelConfig(noise_floor=0.05, initial_noise=0.06)
    model = opt._fit_model(mc, X, y)
    # The GreaterThan constraint lower bound should reflect the configured floor.
    constraint = model.likelihood.noise_covar.raw_noise_constraint
    assert float(constraint.lower_bound) == pytest.approx(0.05)


def test_propose_one_passes_acquisition_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Custom acquisition knobs reach optimize_acqf with the mc_samples shape.

    The sampler on the acquisition function must use the configured sample shape.
    """
    import smaug.agents.async_simoptagent as mod

    captured: dict[str, object] = {}

    def fake_optimize_acqf(
        **kwargs: object,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Capture optimize_acqf kwargs and return a fixed candidate."""
        captured.update(kwargs)
        # kwargs mixes tensors, ints, dicts and the acqf; bounds is a Tensor.
        d = cast(torch.Tensor, kwargs["bounds"]).shape[-1]
        return torch.full((1, d), 0.5, dtype=torch.double), torch.tensor(0.0)

    monkeypatch.setattr(mod, "optimize_acqf", fake_optimize_acqf)

    opt = _bare_opt_agent()
    X, y = _train_data(d=2)
    model = opt._fit_model(ModelConfig(), X, y)
    acq = AcquisitionConfig(
        num_restarts=5, raw_samples=64, batch_limit=2, maxiter=17, mc_samples=32
    )
    x01, acq_value = opt._propose_one(acq, ModelConfig(), model, X, None)

    assert captured["num_restarts"] == 5
    assert captured["raw_samples"] == 64
    assert captured["options"] == {"batch_limit": 2, "maxiter": 17}
    assert captured["q"] == 1
    # Sampler on the acqf should carry the configured sample shape.
    acqf = captured["acq_function"]
    assert acqf.sampler.sample_shape == torch.Size([32])
    assert x01.shape == (2,)
    # The acquisition value from optimize_acqf is now retained (diagnostics).
    assert acq_value == pytest.approx(0.0)


def test_propose_one_default_uses_no_sampler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With mc_samples unset, no sampler is passed (BoTorch implicit default)."""
    import smaug.agents.async_simoptagent as mod

    captured: dict[str, object] = {}

    def fake_optimize_acqf(
        **kwargs: object,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Capture optimize_acqf kwargs and return a fixed candidate."""
        captured.update(kwargs)
        # kwargs mixes tensors, ints, dicts and the acqf; bounds is a Tensor.
        d = cast(torch.Tensor, kwargs["bounds"]).shape[-1]
        return torch.full((1, d), 0.5, dtype=torch.double), torch.tensor(0.0)

    monkeypatch.setattr(mod, "optimize_acqf", fake_optimize_acqf)

    opt = _bare_opt_agent()
    X, y = _train_data(d=2)
    model = opt._fit_model(ModelConfig(), X, y)
    opt._propose_one(AcquisitionConfig(), ModelConfig(), model, X, None)

    acqf = captured["acq_function"]
    # BoTorch's default sampler shape is 512 for MC acquisitions; the important
    # invariant is that we did NOT inject a custom 256/other sampler ourselves.
    # Assert the default path produced a sampler with the BoTorch default shape.
    assert acqf.sampler.sample_shape == torch.Size([512])


# ---------------------------------------------------------------------------
# Sobol config default equals prior behavior
# ---------------------------------------------------------------------------
def test_sobol_config_defaults() -> None:
    """SobolConfig defaults match the previous hardcoded behavior."""
    s = SobolConfig.from_dict(None)
    assert s.scramble is True
    assert s.seed is None
