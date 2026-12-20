"""Evaluation part 1: simulated power matches the analytic power formula."""

import math

import numpy as np
import pytest

from experiment_flight_sim.analytic import (
    doubled_duration_power,
    needed_duration_days,
    needed_duration_weeks,
    smallest_detectable_effect,
    user_level_power,
)
from experiment_flight_sim.designs import user_level
from experiment_flight_sim.engine import simulate_runs
from experiment_flight_sim.intake import SIMULATION_DEFAULTS


@pytest.mark.parametrize("n_users", [5_000, 20_000])
def test_simulated_power_matches_formula(n_users):
    spec = {**SIMULATION_DEFAULTS, "n_users": n_users}
    expected = user_level_power(spec)
    rng = np.random.default_rng(11)
    runs = simulate_runs(user_level, None, spec, spec["true_effect"], 400, rng)
    simulated = runs["significant"].mean()
    # 400 runs: Monte Carlo SE is at most 2.5 points; allow ~3 SE.
    assert simulated == pytest.approx(expected, abs=0.075)


# ------------------------------------------- smallest lift / twice as long (#23)

def test_smallest_detectable_effect_round_trips_to_target_power():
    spec = {**SIMULATION_DEFAULTS, "n_users": 15_000}
    lift = smallest_detectable_effect(spec)
    assert lift is not None and lift > spec["true_effect"]
    assert user_level_power({**spec, "true_effect": lift}) == pytest.approx(0.8, abs=1e-6)
    # A different target power moves the lift in the right direction.
    harder = smallest_detectable_effect(spec, target_power=0.9)
    assert harder > lift


def test_geo_needs_a_bigger_lift_than_user_level_for_the_same_spec():
    """Cluster designs lose precision: the same test catches a smaller lift
    with a plain split than when whole groups are split."""
    spec = {**SIMULATION_DEFAULTS, "n_users": 15_000, "n_regions": 20}
    plain = smallest_detectable_effect(spec, design="user_level")
    clustered = smallest_detectable_effect(spec, design="geo")
    assert plain is not None and clustered is not None
    assert clustered > plain


def test_smallest_detectable_effect_has_no_formula_for_switchback():
    spec = {**SIMULATION_DEFAULTS, "n_users": 15_000, "n_regions": 20}
    assert smallest_detectable_effect(spec, design="switchback") is None
    # CUPED uses the user-level formula (the conservative floor: it ignores
    # the variance reduction the pre-period data would give).
    assert smallest_detectable_effect(spec, design="cuped") == pytest.approx(
        smallest_detectable_effect(spec, design="user_level")
    )


def test_doubled_duration_power_grows_for_user_level_and_is_none_for_groups():
    spec = {**SIMULATION_DEFAULTS, "n_users": 15_000, "n_regions": 20}
    now, twice = doubled_duration_power(spec)
    assert now == pytest.approx(user_level_power(spec))
    assert twice == pytest.approx(user_level_power({**spec, "days": 2 * spec["days"]}))
    assert twice > now
    # No duration number for cluster designs or switchback: with a fixed
    # number of groups, running longer barely helps.
    assert doubled_duration_power(spec, design="geo") is None
    assert doubled_duration_power(spec, design="switchback") is None


# ------------------------------------ needed length for 80% power (5d)
@pytest.mark.parametrize(
    "n_users, days, effect",
    [
        (60_000, 28, 0.02),
        (80_000, 21, 0.02),
        (50_000, 28, 0.025),
        (40_000, 14, 0.04),
    ],
)
def test_needed_duration_round_trips_to_target_power_for_user_level(
    n_users, days, effect
):
    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": n_users,
        "days": days,
        "true_effect": effect,
    }
    needed = needed_duration_days(spec)
    assert needed is not None and math.isfinite(needed)
    assert needed == int(needed)
    at_needed = {**spec, "days": needed}
    assert user_level_power(at_needed) >= 0.8
    assert user_level_power({**spec, "days": needed - 1}) < 0.8
    assert user_level_power(at_needed) == pytest.approx(0.8, abs=0.05)
    # CUPED uses the same (conservative) user-level formula.
    assert needed_duration_days(spec, design="cuped") == pytest.approx(needed)
    assert needed_duration_weeks(spec) == pytest.approx(needed / 7.0)


@pytest.mark.parametrize("n_users", [2_000, 5_000, 15_000])
def test_needed_duration_is_infinite_when_power_has_a_ceiling(n_users):
    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": n_users,
        "days": 28,
        "true_effect": 0.03,
    }
    needed = needed_duration_days(spec)
    assert needed == float("inf")
    assert needed_duration_weeks(spec) == float("inf")


def test_needed_duration_has_no_formula_for_switchback_or_tiny_geo():
    spec = {**SIMULATION_DEFAULTS, "n_users": 60_000, "n_regions": 5}
    assert needed_duration_days(spec, design="switchback") is None
    assert needed_duration_weeks(spec, design="switchback") is None
    assert needed_duration_days({**spec, "n_regions": 1}, design="geo") is None


def test_needed_duration_geo_uses_design_effect_and_is_longer_than_user_level():
    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": 60_000,
        "n_regions": 5,
        "days": 28,
        "true_effect": 0.03,
    }
    plain = needed_duration_days(spec, design="user_level")
    clustered = needed_duration_days(spec, design="geo")
    assert plain is not None and clustered is not None
    if math.isfinite(plain) and math.isfinite(clustered):
        assert clustered >= plain
    # At the geo needed length, the smallest lift detectable is the effect;
    # one day less is not enough.
    if math.isfinite(clustered):
        assert clustered == int(clustered)
        lift = smallest_detectable_effect({**spec, "days": clustered}, design="geo")
        assert lift is not None and lift <= spec["true_effect"]
        shorter = smallest_detectable_effect(
            {**spec, "days": clustered - 1}, design="geo"
        )
        assert shorter is not None and shorter > spec["true_effect"]
