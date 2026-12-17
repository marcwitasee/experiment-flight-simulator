"""Geo / cluster test: whole clusters (regions or accounts) are randomized.

Every unit in a cluster gets the same arm for the whole test, so units inside
a cluster are never split. Estimate: relative lift between the mean per-cluster
outcome per unit in each arm, with a Welch-style delta-method standard error
(using the between-cluster variance in each arm) and a t distribution with
n_clusters - 2 degrees of freedom — the small-sample correction a cluster test
needs with only a handful of clusters per side.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

# One row per cluster for the whole test is enough.
GRAIN = "cluster"
MIN_CLUSTERS = 4


def time_edges(spec: dict) -> list[int]:
    """No day-level detail: one total per cluster for the whole test."""
    return []


def assign(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> np.ndarray:
    """0/1 treatment per row: whole clusters, at least one per side.

    Raises ValueError when the spec has fewer than 4 regions/groups: a cluster
    test needs at least 2 clusters per arm for the between-cluster variance.
    The count comes from the spec, not the data.
    """
    n_clusters = int(spec["n_regions"])
    if n_clusters < MIN_CLUSTERS:
        raise ValueError("geo needs at least 4 regions or groups (2 per side)")
    split = float(spec.get("split", 0.5))
    n_treated = int(round(split * n_clusters))
    n_treated = min(max(n_treated, 1), n_clusters - 1)
    treated_clusters = rng.choice(n_clusters, size=n_treated, replace=False)
    flags = np.zeros(n_clusters, dtype=np.int8)
    flags[treated_clusters] = 1
    return flags[data["cluster_id"].to_numpy()]


def _summarize_t(effect: float, se: float, df: int, alpha: float) -> dict:
    """CI and two-sided p-value from t(df) instead of the normal."""
    if not np.isfinite(se) or se <= 0 or df < 1:
        return {
            "effect": effect,
            "se": se,
            "ci_low": float("-inf"),
            "ci_high": float("inf"),
            "p_value": 1.0,
        }
    t_crit = float(stats.t.ppf(1.0 - alpha / 2.0, df))
    p_value = 2.0 * float(stats.t.sf(abs(effect) / se, df))
    return {
        "effect": effect,
        "se": se,
        "ci_low": effect - t_crit * se,
        "ci_high": effect + t_crit * se,
        "p_value": p_value,
    }


def estimate(data: pd.DataFrame, alpha: float = 0.05) -> dict:
    """Keys: effect, se, ci_low, ci_high, p_value (effect is relative lift)."""
    clusters = data.groupby("cluster_id", sort=False).agg(
        outcome=("outcome", "sum"),
        units=("n_units", "sum"),
        treated=("treated", "first"),
    )
    # Mean outcome per unit in each cluster (relative lift is scale-free, so no
    # per-day division is needed — same convention as user_level).
    y = (clusters["outcome"] / clusters["units"]).to_numpy(dtype=float)
    treated = clusters["treated"].to_numpy() == 1
    y_t, y_c = y[treated], y[~treated]
    df = len(y) - 2
    if len(y_t) < 2 or len(y_c) < 2 or not y_c.mean() > 0:
        return _summarize_t(0.0, float("inf"), df, alpha)
    m_t, m_c = float(y_t.mean()), float(y_c.mean())
    ratio = m_t / m_c
    var_m_t = y_t.var(ddof=1) / len(y_t)
    var_m_c = y_c.var(ddof=1) / len(y_c)
    se = ratio * np.sqrt(var_m_t / m_t**2 + var_m_c / m_c**2)
    return _summarize_t(float(ratio - 1.0), float(se), df, alpha)
