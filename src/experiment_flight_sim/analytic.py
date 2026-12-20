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

import math

import numpy as np
from scipy import stats

from experiment_flight_sim.data import CLUSTER_SD, UNIT_SHAPE


def _power_for_se(spec: dict, design_effect: float, alpha: float) -> float:
    se = _relative_se(spec, design_effect=design_effect)
    z = stats.norm.ppf(1.0 - alpha / 2.0)
    return float(stats.norm.cdf(abs(float(spec["true_effect"])) / se - z))


def user_level_power(spec: dict, alpha: float = 0.05) -> float:
    """Analytic power of the user-level test for the spec's true effect."""
    return _power_for_se(spec, 1.0, alpha)


def _relative_se(spec: dict, *, design_effect: float = 1.0) -> float:
    """Relative-lift standard error of a 50/50 two-arm test on this spec.

    ``design_effect`` inflates the variance (the geo / cluster test uses
    ``geo_design_effect``); 1.0 is the plain user-level test, which CUPED
    builds on (its variance reduction depends on the pre-period data, so the
    formula without it is the conservative floor).
    """
    n = int(spec["n_users"])
    split = float(spec.get("split", 0.5))
    mu = float(spec["baseline"]) * int(spec["days"])
    var = mu + mu**2 / UNIT_SHAPE + mu**2 * (np.exp(CLUSTER_SD**2) - 1.0)
    return float(
        np.sqrt(design_effect * (var / (n * split) + var / (n * (1.0 - split)))) / mu
    )


def smallest_detectable_effect(
    spec: dict,
    *,
    design: str = "user_level",
    target_power: float = 0.8,
    alpha: float = 0.05,
) -> float | None:
    """Smallest relative lift the design catches with ``target_power`` power.

    Closed-form inverse of the power formula above (power = Phi(effect/se
    - z), so effect = se * (z + Phi^-1(target_power))). Only the user-level /
    CUPED test and the geo (cluster) test have formulas: geo inflates the
    variance by ``geo_design_effect``. Switchback has no formula — the city
    x day panel's variance depends on the block pattern — so it returns
    None and the caller says so in plain words instead of a number.
    """
    if design == "switchback":
        return None
    design_effect = 1.0
    if design == "geo":
        if int(spec.get("n_regions", 0) or 0) < 2:
            return None
        design_effect = geo_design_effect(spec)
    se = _relative_se(spec, design_effect=design_effect)
    z = stats.norm.ppf(1.0 - alpha / 2.0)
    return float(se * (z + stats.norm.ppf(target_power)))


def doubled_duration_power(
    spec: dict, *, design: str = "user_level"
) -> tuple[float, float] | None:
    """(power now, power at twice the test length) from the formula, or None.

    Doubling the days doubles the expected per-user count, which shrinks the
    relative standard error — for the user-level / CUPED test only. Cluster
    designs (geo) and switchback return None: with a fixed number of groups,
    running longer barely helps there, and the caller says that in plain
    words instead of quoting numbers the formula cannot back.
    """
    if design in ("geo", "switchback"):
        return None
    days = int(spec["days"])
    return (
        user_level_power(spec),
        user_level_power({**spec, "days": 2 * days}),
    )


def needed_duration_days(
    spec: dict,
    *,
    design: str = "user_level",
    target_power: float = 0.8,
    alpha: float = 0.05,
) -> float | None:
    """Days the test needs to reach ``target_power`` for the spec's lift.

    User-level / CUPED use the closed-form inverse of the analytic formula;
    geo uses the same formula with the standard error inflated by
    ``sqrt(geo_design_effect)`` and solves for days by bisection. Returns None
    when the design has no formula (switchback, or geo with fewer than two
    groups) and ``float("inf")`` when even an arbitrarily long test cannot
    reach the target (between-user noise puts a ceiling on power).
    """
    if design == "switchback":
        return None
    if design == "geo" and int(spec.get("n_regions", 0) or 0) < 2:
        return None
    effect = abs(float(spec["true_effect"]))
    if effect <= 0:
        return float("inf")
    z = stats.norm.ppf(1.0 - alpha / 2.0)
    k = z + stats.norm.ppf(target_power)
    if design in ("user_level", "cuped"):
        n = int(spec["n_users"])
        split = float(spec.get("split", 0.5))
        baseline = float(spec["baseline"])
        if not 0 < split < 1 or baseline <= 0 or n <= 0:
            return None
        factor = 1.0 / (split * (1.0 - split))
        floor = 1.0 / UNIT_SHAPE + (math.exp(CLUSTER_SD**2) - 1.0)
        need = (effect / k) ** 2
        denom = (n / factor) * need - floor
        if denom <= 0:
            return float("inf")
        # Whole days: the power formula truncates days to an integer.
        return float(math.ceil((1.0 / denom) / baseline))

    def power_at(days: float) -> float:
        candidate = {**spec, "days": days}
        return _power_for_se(candidate, geo_design_effect(candidate), alpha)

    current = float(spec["days"])
    if power_at(current) >= target_power:
        return current
    if power_at(1e6) < target_power:
        return float("inf")
    lo, hi = current, max(current * 2.0, 1.0)
    while power_at(hi) < target_power and hi < 1e7:
        lo, hi = hi, hi * 2.0
    if hi >= 1e7 and power_at(hi) < target_power:
        return float("inf")
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if power_at(mid) >= target_power:
            hi = mid
        else:
            lo = mid
    return float(math.ceil(hi))


def needed_duration_weeks(
    spec: dict,
    *,
    design: str = "user_level",
    target_power: float = 0.8,
    alpha: float = 0.05,
) -> float | None:
    """Days needed to reach ``target_power``, in weeks (inf stays inf)."""
    days = needed_duration_days(
        spec, design=design, target_power=target_power, alpha=alpha
    )
    if days is None:
        return None
    return days / 7.0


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
