"""Textbook power formula for the user-level design, to check the simulator.

Per-user total orders over the test follow a Poisson-gamma model with a
lognormal cluster multiplier (see ``data.py``), so

    mean  mu  = baseline * days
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
    mu = float(spec["baseline"]) * int(spec["days"])
    var = mu + mu**2 / UNIT_SHAPE + mu**2 * (np.exp(CLUSTER_SD**2) - 1.0)
    se = np.sqrt(var / (n * split) + var / (n * (1.0 - split))) / mu
    z = stats.norm.ppf(1.0 - alpha / 2.0)
    return float(stats.norm.cdf(abs(float(spec["true_effect"])) / se - z))


def geo_design_effect(spec: dict) -> float:
    """Design effect of the geo (cluster) test vs the user-level test.

    Per-user totals over the test follow the same Poisson-gamma-lognormal model
    as above (see ``data.py``). With ``mu = baseline * days`` the expected
    per-user total, the city-level (cluster) share of the variance is

        ICC = mu^2 (exp(CLUSTER_SD^2) - 1)
              / [mu + mu^2 ((1 + 1 / UNIT_SHAPE) exp(CLUSTER_SD^2) - 1)]

    and, with ``mbar = n_users / n_regions`` users per city on average, the
    cluster-randomized design effect is ``1 + (mbar - 1) * ICC``. geo splits
    the ``k = n_regions`` cities exactly half-and-half (sampling without
    replacement), which multiplies the variance by ``k / (k - 1)``. The
    unequal-size correction is left out: city sizes vary by a few percent
    (CV^2 < 0.01), which moves the result by under 1%.
    """
    k = int(spec["n_regions"])
    if k < 2:
        raise ValueError("geo needs at least 2 regions or groups")
    n = int(spec["n_users"])
    mu = float(spec["baseline"]) * int(spec["days"])
    exp_sd2 = float(np.exp(CLUSTER_SD**2))
    between = mu**2 * (exp_sd2 - 1.0)
    total = mu + mu**2 * ((1.0 + 1.0 / UNIT_SHAPE) * exp_sd2 - 1.0)
    icc = between / total
    mbar = n / k
    return float((1.0 + (mbar - 1.0) * icc) * k / (k - 1.0))
