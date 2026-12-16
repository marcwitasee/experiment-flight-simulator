"""Failure plug-ins: each passes validation and moves results the right way.

Uses the small validation population (5,000 users) and 200 runs to stay fast.
"""

import numpy as np
import pytest

from experiment_flight_sim.designs import switchback, user_level
from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.failures import carryover, peeking, spillover, srm
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.sweeps import sweep_block_days
from experiment_flight_sim.validation import VALIDATION_SPEC, validate_failure

SPEC = {**SIMULATION_DEFAULTS, **VALIDATION_SPEC}
FAILURES = [spillover, srm, peeking, carryover]


def _metrics(design, failure, n_runs=200, **overrides):
    return cell_metrics(design, failure, {**SPEC, **overrides}, n_runs, np.random.default_rng(5))


@pytest.mark.parametrize("failure", FAILURES, ids=lambda f: f.__name__.rsplit(".", 1)[-1])
@pytest.mark.parametrize("design", [user_level, switchback], ids=["user_level", "switchback"])
def test_failure_passes_validation(failure, design):
    result = validate_failure(failure, design)
    assert result["passed"], result


def test_spillover_shrinks_user_level_estimate():
    m = _metrics(user_level, spillover, spillover_leak=0.30)
    # 30% leak leaves roughly 70% of the effect.
    assert -45 < m["bias_pct"] < -15


def test_spillover_does_not_touch_switchback():
    clean = _metrics(switchback, None)
    leaky = _metrics(switchback, spillover, spillover_leak=0.30)
    assert leaky["mean_estimate"] == pytest.approx(clean["mean_estimate"], rel=1e-9)


def test_srm_biases_upward():
    assert _metrics(user_level, srm, srm_loss=0.05)["bias_pct"] > 20


def test_peeking_inflates_false_positives():
    assert _metrics(user_level, peeking, peek_daily=7)["false_positive_rate"] > 0.08


def test_carryover_biases_short_switchback_blocks_down():
    assert _metrics(switchback, carryover, carryover=0.5, block_days=1)["bias_pct"] < -15


def test_carryover_leaves_user_level_alone():
    clean = _metrics(user_level, None)
    carried = _metrics(user_level, carryover, carryover=0.5)
    assert carried["mean_estimate"] == pytest.approx(clean["mean_estimate"], rel=1e-9)


def test_block_sweep_recommends_a_longer_block_under_carryover():
    table, best = sweep_block_days({**SPEC, "carryover": 0.5}, n_runs=150)
    assert list(table["block_days"]) == [1, 2, 3, 7]
    assert best is not None and best > 1
