"""Evaluation part 1: simulated power matches the analytic power formula."""

import numpy as np
import pytest

from experiment_flight_sim.analytic import user_level_power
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
