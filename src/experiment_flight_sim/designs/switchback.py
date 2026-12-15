"""Switchback test: each cluster flips between treatment and control over time.

Randomization unit is a (cluster, time block) cell; every unit in a cluster
gets the same arm during a block. Estimate: OLS on cell means with cluster and
day fixed effects, heteroskedasticity-robust SEs (each cell is its own
randomization cluster), reported as relative lift over the control mean.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from experiment_flight_sim.designs.user_level import summarize

# Length of one switchback block in days, unless spec["block_days"] is set.
BLOCK_DAYS = 1


def _block(data: pd.DataFrame, spec: dict | None = None) -> np.ndarray:
    block_days = int((spec or {}).get("block_days", BLOCK_DAYS))
    return data["day"].to_numpy() // block_days


def assign(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> np.ndarray:
    """0/1 treatment per row, drawn independently for each (cluster, block)."""
    split = float(spec.get("split", 0.5))
    cluster = data["cluster_id"].to_numpy()
    block = _block(data, spec)
    n_clusters = int(cluster.max()) + 1
    n_blocks = int(block.max()) + 1
    cell_treated = (rng.random((n_clusters, n_blocks)) < split).astype(np.int8)
    return cell_treated[cluster, block]


def estimate(data: pd.DataFrame, alpha: float = 0.05) -> dict:
    """Keys: effect, se, ci_low, ci_high, p_value (effect is relative lift)."""
    cells = (
        data.groupby(["cluster_id", "day"], sort=False)
        .agg(outcome=("outcome", "mean"), treated=("treated", "first"))
        .reset_index()
    )
    control_mean = cells.loc[cells["treated"] == 0, "outcome"].mean()
    if cells["treated"].nunique() < 2 or not control_mean > 0:
        return summarize(0.0, float("inf"), alpha)

    fit = smf.ols("outcome ~ treated + C(cluster_id) + C(day)", data=cells).fit(cov_type="HC1")
    effect = float(fit.params["treated"]) / control_mean
    se = float(fit.bse["treated"]) / control_mean
    return summarize(effect, se, alpha)
