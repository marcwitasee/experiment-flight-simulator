"""Geo / cluster design plug-in: validation, guards, assignment, failure checks."""

import numpy as np
import pytest

from experiment_flight_sim import run_simulation
from experiment_flight_sim.data import generate_data
from experiment_flight_sim.designs import geo
from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.failures import carryover, peeking, spillover
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.simulation import is_simulated
from experiment_flight_sim.validation import VALIDATION_SPEC, validate_design

SPEC = {**SIMULATION_DEFAULTS, **VALIDATION_SPEC}


def test_geo_is_a_real_engine_cell():
    assert is_simulated("geo", "none")
    assert is_simulated("geo", "spillover")


def test_geo_passes_design_validation():
    result = validate_design(geo, n_runs=500, seed=42)
    assert result["passed"], result
    assert abs(result["bias_pct"]) < 5
    assert 0.03 <= result["false_positive_rate"] <= 0.07
    assert 0.93 <= result["ci_coverage"] <= 0.97
    assert np.isfinite(result["sd_estimate"]) and result["sd_estimate"] > 0


def test_geo_requires_at_least_four_clusters():
    rng = np.random.default_rng(0)
    spec = {**VALIDATION_SPEC, "n_regions": 3}
    data = generate_data(spec, rng)
    with pytest.raises(ValueError, match="geo needs at least 4 regions or groups"):
        geo.assign(data, spec, rng)


def test_geo_too_few_regions_returns_note_instead_of_numbers():
    result = run_simulation({**VALIDATION_SPEC, "n_regions": 3}, ["geo"], ["none"], n_runs=5)
    row = result.iloc[0]
    assert np.isnan(row["bias_pct"])
    assert np.isnan(row["power"])
    assert row["note"] == "geo needs at least 4 regions or groups (2 per side)"


def test_all_units_in_a_cluster_share_one_assignment():
    rng = np.random.default_rng(0)
    data = generate_data(VALIDATION_SPEC, rng)  # unit grain: one row per user
    data["treated"] = geo.assign(data, VALIDATION_SPEC, rng)
    assert (data.groupby("cluster_id")["treated"].nunique() == 1).all()
    by_cluster = data.groupby("cluster_id")["treated"].first()
    # 50/50 split of 20 regions: 10 treated, 10 control.
    assert by_cluster.sum() == 10
    assert len(by_cluster) == 20


def test_geo_assignment_keeps_one_cluster_per_side_at_the_extreme():
    rng = np.random.default_rng(0)
    spec = {**VALIDATION_SPEC, "n_regions": 4, "split": 0.0}
    data = generate_data(spec, rng)
    treated = geo.assign(data, spec, rng)
    n_treated_clusters = data.assign(t=treated).groupby("cluster_id")["t"].first().sum()
    assert n_treated_clusters == 1  # clamped: at least one cluster treated
    assert 0 < treated.mean() < 1  # and at least one control cluster left


def test_spillover_leaves_geo_unbiased():
    # No cluster has both groups, so there is nobody to leak to: the cell is
    # exactly the no-failure cell for the same seed. (Absolute bias is pinned
    # by validate_design above; at 100 runs the mean estimate is too noisy.)
    clean = cell_metrics(geo, None, SPEC, 100, np.random.default_rng(5))
    leaky = cell_metrics(geo, spillover, SPEC, 100, np.random.default_rng(5))
    assert leaky == clean


def test_carryover_does_nothing_to_geo():
    # Geo never switches arms, so nothing lingers.
    clean = cell_metrics(geo, None, SPEC, 100, np.random.default_rng(5))
    carried = cell_metrics(geo, carryover, SPEC, 100, np.random.default_rng(5))
    assert carried == clean


def _old_groupby_estimate(data, alpha=0.05):
    """The pre-NumPy estimate (pandas groupby), kept here to pin exact equality."""
    clusters = data.groupby("cluster_id", sort=False).agg(
        outcome=("outcome", "sum"),
        units=("n_units", "sum"),
        treated=("treated", "first"),
    )
    y = (clusters["outcome"] / clusters["units"]).to_numpy(dtype=float)
    treated = clusters["treated"].to_numpy() == 1
    y_t, y_c = y[treated], y[~treated]
    df = len(y) - 2
    if len(y_t) < 2 or len(y_c) < 2 or not y_c.mean() > 0:
        return geo._summarize_t(0.0, float("inf"), df, alpha)
    m_t, m_c = float(y_t.mean()), float(y_c.mean())
    ratio = m_t / m_c
    var_m_t = y_t.var(ddof=1) / len(y_t)
    var_m_c = y_c.var(ddof=1) / len(y_c)
    se = ratio * np.sqrt(var_m_t / m_t**2 + var_m_c / m_c**2)
    return geo._summarize_t(float(ratio - 1.0), float(se), df, alpha)


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4])
@pytest.mark.parametrize("edges", [None, [7, 14]], ids=["one_bin", "three_bins"])
def test_estimate_matches_old_groupby_version(seed, edges):
    """The NumPy estimate is bit-for-bit the old statistics (single or many bins)."""
    rng = np.random.default_rng(seed)
    data = generate_data(SPEC, rng, "cluster", edges)
    data["treated"] = geo.assign(data, SPEC, rng)
    data["rate"] = data["base_rate"] * (1.0 + 0.03 * data["treated"])
    data["outcome"] = rng.poisson(data["rate"].to_numpy())
    new = geo.estimate(data)
    old = _old_groupby_estimate(data)
    for key in ("effect", "se", "ci_low", "ci_high", "p_value"):
        assert new[key] == pytest.approx(old[key], rel=1e-12, abs=1e-12), (seed, key)


def test_peeking_works_with_geo():
    # The engine still checks at each look; 7 looks inflate false wins.
    one_look = cell_metrics(geo, peeking, {**SPEC, "peek_daily": 1}, 200, np.random.default_rng(5))
    seven = cell_metrics(geo, peeking, {**SPEC, "peek_daily": 7}, 200, np.random.default_rng(5))
    assert np.isfinite(seven["false_positive_rate"])
    assert seven["false_positive_rate"] > 0.07
    assert seven["false_positive_rate"] > one_look["false_positive_rate"]


def test_geo_estimate_ignores_clusters_with_zero_units():
    """Many clusters, few users (S5: 1,200 companies, 15,000 users): a cluster
    can draw no units, so its row is 0 units / 0 outcome and must not turn the
    estimate into NaN."""
    import pandas as pd

    data = pd.DataFrame({
        "cluster_id": [0, 1, 2, 3, 4, 5],
        "n_units": [0, 10, 10, 10, 10, 10],
        "outcome": [0, 5, 6, 10, 11, 12],
        "treated": [0, 0, 0, 1, 1, 1],
    })
    result = geo.estimate(data)
    assert all(
        np.isfinite(result[k]) for k in ("effect", "se", "ci_low", "ci_high")
    )
    without = geo.estimate(data.iloc[1:].reset_index(drop=True))
    for key in ("effect", "se", "ci_low", "ci_high", "p_value"):
        assert result[key] == pytest.approx(without[key])
