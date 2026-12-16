"""Textbook power formula for the user-level design, to check the simulator.

Per-user total orders over the test follow a Poisson-gamma model with a
lognormal cluster multiplier (see ``data.py``), so

    mean  mu  = baseline / 7 * days
    var   = mu + mu^2 / UNIT_SHAPE + mu^2 * (exp(CLUSTER_SD^2) - 1)

The relative lift's standard error is then about sqrt(var/n_t + var/n_c) / mu,
and power for a two-sided z-test at level alpha is
Phi(|effect| / se - z_{1-alpha/2}) (ignoring the tiny opposite tail).
"""

from __future__ import annotations

import numpy as np
from scipy import stats

from experiment_flight_sim.data import CLUSTER_SD, UNIT_SHAPE


def user_level_power(spec: dict, alpha: float = 0.05) -> float:
    """Analytic power of the user-level test for the spec's true effect."""
    n = int(spec["n_users"])
    split = float(spec.get("split", 0.5))
    mu = float(spec["baseline"]) / 7.0 * int(spec["days"])
    var = mu + mu**2 / UNIT_SHAPE + mu**2 * (np.exp(CLUSTER_SD**2) - 1.0)
    se = np.sqrt(var / (n * split) + var / (n * (1.0 - split))) / mu
    z = stats.norm.ppf(1.0 - alpha / 2.0)
    return float(stats.norm.cdf(abs(float(spec["true_effect"])) / se - z))
