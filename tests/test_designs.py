"""Statistical tests for the design plug-ins (build plan, Statistical layer).

No failure, fixed seed, 500 runs: bias < 5% of the true effect, CI coverage
93–97%, false-positive rate under the null 3–7%.
"""

import math
import types

import pytest

from experiment_flight_sim.designs import switchback, user_level
from experiment_flight_sim.validation import validate_design, validate_failure

DESIGNS = [user_level, switchback]


@pytest.mark.parametrize("design", DESIGNS, ids=lambda d: d.__name__.rsplit(".", 1)[-1])
def test_design_passes_validation(design):
    result = validate_design(design, n_runs=500, seed=42)
    assert result["passed"], result


@pytest.mark.parametrize("design", DESIGNS, ids=lambda d: d.__name__.rsplit(".", 1)[-1])
def test_assign_keeps_units_or_cells_together(design):
    import numpy as np

    from experiment_flight_sim.data import generate_data
    from experiment_flight_sim.validation import VALIDATION_SPEC

    rng = np.random.default_rng(0)
    data = generate_data(VALIDATION_SPEC, rng)
    data["treated"] = design.assign(data, VALIDATION_SPEC, rng)
    group = ["unit_id"] if design is user_level else ["cluster_id", "day"]
    assert (data.groupby(group)["treated"].nunique() == 1).all()
    assert 0.4 < data["treated"].mean() < 0.6


def _toy_failure(no_op_at_zero: bool):
    def apply(data, spec, rng):
        leak = spec.get("spillover_leak", 0.3) if no_op_at_zero else 0.3
        data = data.copy()
        data.loc[data["treated"] == 0, "rate"] *= 1 + 0.03 * leak
        return data

    return types.SimpleNamespace(INTENSITY_KEY="spillover_leak", apply=apply)


def test_validate_failure_accepts_good_module():
    assert validate_failure(_toy_failure(True), user_level)["passed"]


def test_validate_failure_rejects_module_that_ignores_its_knob():
    assert not validate_failure(_toy_failure(False), user_level)["passed"]


def test_validate_failure_rejects_crashing_module():
    def apply(data, spec, rng):
        raise RuntimeError("boom")

    bad = types.SimpleNamespace(INTENSITY_KEY="x", apply=apply)
    result = validate_failure(bad, user_level)
    assert not result["passed"] and "boom" in result["error"]


def test_switchback_rejects_fewer_than_two_time_blocks():
    """days=1 with 1-day blocks leaves a single block; assign refuses."""
    import numpy as np

    from experiment_flight_sim.data import generate_data
    from experiment_flight_sim.validation import VALIDATION_SPEC

    rng = np.random.default_rng(0)
    spec = {**VALIDATION_SPEC, "days": 1, "block_days": 1}
    data = generate_data(spec, rng)
    with pytest.raises(ValueError, match="switchback needs at least 2 time blocks"):
        switchback.assign(data, spec, rng)


def test_switchback_rejects_days_under_two_blocks():
    """days=10 with 7-day blocks gives one full block plus 3 stray days: refuse."""
    import numpy as np

    from experiment_flight_sim.data import generate_data
    from experiment_flight_sim.validation import VALIDATION_SPEC

    rng = np.random.default_rng(0)
    spec = {**VALIDATION_SPEC, "days": 10, "block_days": 7}
    data = generate_data(spec, rng)
    with pytest.raises(ValueError, match="switchback needs at least 2 time blocks"):
        switchback.assign(data, spec, rng)


def test_switchback_estimate_cant_tell_when_effect_is_not_identified():
    """A 7-day-block test looked at on day 6 has one time block: every cluster
    has a single arm, so treated is collinear with the cluster fixed effects."""
    import numpy as np

    from experiment_flight_sim.data import apply_effect, draw_outcomes, generate_data
    from experiment_flight_sim.validation import VALIDATION_SPEC

    rng = np.random.default_rng(0)
    spec = {**VALIDATION_SPEC, "days": 28, "block_days": 7}
    data = generate_data(spec, rng, grain="cluster", bin_edges=range(1, 28))
    data["treated"] = switchback.assign(data, spec, rng)
    data = draw_outcomes(apply_effect(data, 0.0), rng)

    early = switchback.estimate(data[data["day"] <= 6], 0.05)
    assert early["p_value"] == 1.0
    assert math.isinf(early["se"]) and early["se"] > 0
    assert early["ci_low"] == float("-inf") and early["ci_high"] == float("inf")

    # From day 13 two blocks are present, so the effect is identified again.
    later = switchback.estimate(data[data["day"] <= 13], 0.05)
    assert math.isfinite(later["se"]) and later["se"] > 0


def test_switchback_estimate_ignores_empty_cells():
    """A cluster with zero units on a day is 0/0: drop it instead of NaN."""
    import numpy as np
    import pandas as pd

    data = pd.DataFrame({
        "cluster_id": [0, 0, 1, 1, 2, 2, 3, 3],
        "day": [0, 1, 0, 1, 0, 1, 0, 1],
        "n_units": [0, 10, 10, 10, 10, 10, 10, 10],
        "outcome": [0, 4, 6, 5, 9, 8, 11, 10],
        "treated": [0, 0, 0, 1, 1, 0, 1, 1],
    })
    result = switchback.estimate(data)
    assert np.isfinite(result["effect"]) and np.isfinite(result["se"])
    without = switchback.estimate(data[data["n_units"] > 0].reset_index(drop=True))
    assert result["effect"] == pytest.approx(without["effect"])
    assert result["se"] == pytest.approx(without["se"])


def test_relative_lift_empty_arm_returns_nan_without_warning():
    """A failure module can leave one arm empty (seen in red-team scoring):
    return no estimate instead of numpy's 'Mean of empty slice' warning."""
    import warnings

    import numpy as np

    from experiment_flight_sim.designs.user_level import relative_lift

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for y_t, y_c in (
            (np.array([]), np.array([1.0, 2.0])),
            (np.array([1.0, 2.0]), np.array([])),
        ):
            effect, se = relative_lift(y_t, y_c)
            assert math.isnan(effect)
            assert math.isinf(se) and se > 0
