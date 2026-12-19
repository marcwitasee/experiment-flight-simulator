"""CUPED design plug-in: validation, power gain, spillover, determinism."""

import numpy as np
import pytest

from experiment_flight_sim.data import apply_effect, draw_outcomes, generate_data
from experiment_flight_sim.designs import cuped, user_level
from experiment_flight_sim.engine import _data_at_looks, cell_metrics, simulate_runs
from experiment_flight_sim.failures import spillover
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.simulation import REAL_DESIGNS, is_simulated
from experiment_flight_sim.validation import VALIDATION_SPEC, validate_design

SPEC = {**VALIDATION_SPEC}


def test_cuped_is_a_real_engine_cell():
    assert is_simulated("cuped", "none")
    assert is_simulated("cuped", "spillover")
    assert REAL_DESIGNS["cuped"] is cuped


def test_cuped_passes_design_validation():
    result = validate_design(cuped, n_runs=500, seed=42)
    assert result["passed"], result
    assert abs(result["bias_pct"]) < 5
    assert 0.03 <= result["false_positive_rate"] <= 0.07
    assert 0.93 <= result["ci_coverage"] <= 0.97
    assert np.isfinite(result["sd_estimate"]) and result["sd_estimate"] > 0


def test_cuped_has_higher_power_than_user_level():
    cuped_metrics = cell_metrics(cuped, None, SPEC, 500, np.random.default_rng(42))
    baseline_metrics = cell_metrics(user_level, None, SPEC, 500, np.random.default_rng(42))
    assert cuped_metrics["power"] > baseline_metrics["power"]
    # The power gain comes from variance reduction: the per-run spread shrinks.
    assert cuped_metrics["sd_estimate"] < baseline_metrics["sd_estimate"]


def test_spillover_still_biases_cuped_like_user_level():
    clean = cell_metrics(cuped, None, SPEC, 500, np.random.default_rng(42))
    leaky = cell_metrics(cuped, spillover, SPEC, 500, np.random.default_rng(42))
    leaky_baseline = cell_metrics(user_level, spillover, SPEC, 500, np.random.default_rng(42))
    assert abs(clean["bias_pct"]) < 5
    # Spillover pulls both designs' estimates down by a large amount.
    assert leaky["bias_pct"] < -10
    assert leaky_baseline["bias_pct"] < -10
    assert np.sign(leaky["bias_pct"]) == np.sign(leaky_baseline["bias_pct"])


def test_cuped_is_deterministic_for_a_seed():
    first = simulate_runs(cuped, None, SPEC, 0.03, 20, np.random.default_rng(7))
    second = simulate_runs(cuped, None, SPEC, 0.03, 20, np.random.default_rng(7))
    for key in ("effects", "covered", "significant"):
        assert np.array_equal(first[key], second[key])


def test_pre_period_covariate_is_unaffected_by_treatment_and_failures():
    spec = {**SPEC, "true_effect": 0.03}
    rng = np.random.default_rng(11)
    data = generate_data(spec, rng, "unit")
    data["treated"] = cuped.assign(data, spec, rng)
    x_assigned = data["pre_outcome"].to_numpy().copy()
    # One pre-period value per unit, drawn before treatment.
    assert (data.groupby("unit_id")["pre_outcome"].nunique() == 1).all()

    treated = apply_effect(data, 0.03)
    untreated = apply_effect(data, 0.0)
    assert np.array_equal(treated["pre_outcome"].to_numpy(), x_assigned)
    assert np.array_equal(untreated["pre_outcome"].to_numpy(), x_assigned)

    leaked = spillover.apply(treated, spec, rng)
    assert np.array_equal(leaked["pre_outcome"].to_numpy(), x_assigned)

    # The collapsed look view the engine feeds to estimate keeps the covariate.
    outcomes = draw_outcomes(leaked, rng)
    (view,) = list(_data_at_looks(outcomes, [spec["days"] - 1], collapse=True))
    assert "pre_outcome" in view.columns
    order = np.argsort(view["unit_id"].to_numpy())
    assert np.array_equal(view["pre_outcome"].to_numpy()[order], x_assigned)


def test_pre_days_override_sets_pre_period_length():
    spec = {**SPEC, "pre_days": 14}
    rng = np.random.default_rng(3)
    short = generate_data(spec, rng, "unit")
    cuped.assign(short, spec, rng)
    rng = np.random.default_rng(3)
    long = generate_data(SPEC, rng, "unit")
    cuped.assign(long, SPEC, rng)
    # Half the pre-period length gives about half the pre-period counts.
    ratio = short["pre_outcome"].mean() / long["pre_outcome"].mean()
    assert 0.4 < ratio < 0.6


def _per_unit_y_x(spec: dict, seed: int = 5) -> tuple[np.ndarray, np.ndarray]:
    """Per-unit test-period total Y and pre-period count X under no effect."""
    rng = np.random.default_rng(seed)
    data = generate_data(spec, rng, "unit")
    data["treated"] = cuped.assign(data, spec, rng)
    data = draw_outcomes(apply_effect(data, 0.0), rng)
    y = data.groupby("unit_id")["outcome"].sum().to_numpy()
    x = data.groupby("unit_id")["pre_outcome"].first().to_numpy()
    return y, x


def test_pre_period_is_not_a_near_copy_of_the_test_period():
    """corr(Y, X) at the app defaults lands in the realistic 0.5-0.7 band.

    Without the period-specific shock (PRE_PERIOD_SHAPE) the pre period
    differed from the test period only by Poisson noise, which is tiny for
    heavy users: corr(Y, X) reached 0.92 at 22.4 expected orders per user.
    """
    y, x = _per_unit_y_x(dict(SIMULATION_DEFAULTS))
    rho = float(np.corrcoef(x, y)[0, 1])
    assert 0.5 <= rho <= 0.7


def test_cuped_variance_reduction_matches_the_correlation():
    """Removing what X explains leaves Var(Y_adj) = Var(Y) * (1 - rho^2).

    The variance reduction is exactly 1 - rho^2 for the pooled-slope CUPED
    adjustment, so the simulated power gain matches the correlation instead
    of overshooting it.
    """
    y, x = _per_unit_y_x(dict(SIMULATION_DEFAULTS))
    rho = float(np.corrcoef(x, y)[0, 1])
    theta = float(np.cov(y, x, ddof=1)[0, 1] / x.var(ddof=1))
    y_adj = y - theta * (x - x.mean())
    reduction = 1.0 - float(y_adj.var(ddof=1) / y.var(ddof=1))
    assert reduction == pytest.approx(rho**2, abs=0.02)
