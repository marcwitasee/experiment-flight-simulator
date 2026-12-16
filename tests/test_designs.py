"""Statistical tests for the design plug-ins (build plan, Statistical layer).

No failure, fixed seed, 500 runs: bias < 5% of the true effect, CI coverage
93–97%, false-positive rate under the null 3–7%.
"""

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
