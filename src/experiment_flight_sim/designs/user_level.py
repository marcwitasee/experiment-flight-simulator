"""User-level A/B test: each unit is randomized once, for the whole test.

Estimate: relative lift in mean outcome per unit (treated vs control), with a
delta-method standard error. Units are the independent observations, so each
unit's rows are summed first.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

# Needs one row per unit; one time bin for the whole test is enough.
GRAIN = "unit"


def time_edges(spec: dict) -> list[int]:
    """Day boundaries this design needs (none beyond the whole test)."""
    return []


def assign(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> np.ndarray:
    """0/1 treatment per row; every row of a unit gets the same arm."""
    split = float(spec.get("split", 0.5))
    units = data["unit_id"].to_numpy()
    n_units = int(units.max()) + 1
    unit_treated = (rng.random(n_units) < split).astype(np.int8)
    return unit_treated[units]


def relative_lift(y_t: np.ndarray, y_c: np.ndarray) -> tuple[float, float]:
    """Relative lift mean(t)/mean(c) - 1 and its delta-method standard error."""
    if len(y_t) == 0 or len(y_c) == 0:
        # A failure module can leave one arm empty: no estimate is possible.
        return float("nan"), float("inf")
    m_t, m_c = y_t.mean(), y_c.mean()
    var_m_t = y_t.var(ddof=1) / len(y_t)
    var_m_c = y_c.var(ddof=1) / len(y_c)
    ratio = m_t / m_c
    se = ratio * np.sqrt(var_m_t / m_t**2 + var_m_c / m_c**2)
    return float(ratio - 1.0), float(se)


def summarize(effect: float, se: float, alpha: float) -> dict:
    """Normal-approximation CI and two-sided p-value."""
    z = stats.norm.ppf(1.0 - alpha / 2.0)
    p_value = 2.0 * stats.norm.sf(abs(effect) / se) if se > 0 else 1.0
    return {
        "effect": effect,
        "se": se,
        "ci_low": effect - z * se,
        "ci_high": effect + z * se,
        "p_value": float(p_value),
    }


def estimate(data: pd.DataFrame, alpha: float = 0.05) -> dict:
    """Keys: effect, se, ci_low, ci_high, p_value (effect is relative lift)."""
    units = data["unit_id"].to_numpy()
    n_units = int(units.max()) + 1
    y = np.bincount(units, weights=data["outcome"].to_numpy(), minlength=n_units)
    t = np.zeros(n_units, dtype=bool)
    t[units] = data["treated"].to_numpy() == 1
    present = np.bincount(units, minlength=n_units) > 0
    effect, se = relative_lift(y[present & t], y[present & ~t])
    return summarize(effect, se, alpha)

