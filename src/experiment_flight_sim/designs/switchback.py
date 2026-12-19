"""Switchback test: each cluster flips between treatment and control over time.

Randomization unit is a (cluster, time block) cell; every unit in a cluster
gets the same arm during a block. Estimate: OLS on cell means with cluster and
day fixed effects, heteroskedasticity-robust SEs (each cell is its own
randomization cluster), reported as relative lift over the control mean.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from experiment_flight_sim.designs.user_level import summarize

# Length of one switchback block in days, unless spec["block_days"] is set.
BLOCK_DAYS = 1
# Only cluster totals are needed, one row per cluster per day.
GRAIN = "cluster"


def time_edges(spec: dict) -> list[int]:
    """Daily bins: the estimator adjusts for day effects."""
    return list(range(1, int(spec["days"])))


def _block(data: pd.DataFrame, spec: dict | None = None) -> np.ndarray:
    block_days = int((spec or {}).get("block_days", BLOCK_DAYS))
    return data["day"].to_numpy() // block_days


def assign(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> np.ndarray:
    """0/1 treatment per row, drawn independently for each (cluster, block).

    Raises ValueError when the spec cannot support the design: fewer than 2
    regions/groups to switch between (n_regions < 2), or fewer than 2 full
    time blocks (days < 2 x block_days). In either case the estimator would be
    degenerate — with one cluster, treatment cannot be separated from the
    cluster effects. Both counts come from the spec, not the data — callers
    may pass data coarsely binned (e.g. one row for the whole test).
    """
    split = float(spec.get("split", 0.5))
    n_regions = int(spec.get("n_regions", 2))
    if n_regions < 2:
        raise ValueError(
            "switchback needs at least 2 regions or groups to switch between"
        )
    days = int(spec["days"])
    block_days = int(spec.get("block_days", BLOCK_DAYS))
    if days < 2 * block_days:
        raise ValueError(
            "switchback needs at least 2 time blocks (days >= 2 x block_days)"
        )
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
        .agg(outcome=("outcome", "sum"), units=("n_units", "sum"), treated=("treated", "first"))
        .reset_index()
    )
    # Drop empty cells (a cluster can draw zero units with many clusters and
    # few users): 0 units would make 0/0 NaN and poison the whole estimate.
    cells = cells[cells["units"] > 0]
    # Mean outcome per unit in the cell, so clusters of any size compare.
    cells["outcome"] = cells["outcome"] / cells["units"]
    control_mean = cells.loc[cells["treated"] == 0, "outcome"].mean()
    if cells["treated"].nunique() < 2 or not control_mean > 0:
        return summarize(0.0, float("inf"), alpha)
    # The effect must be identified against the fixed effects. With fewer than
    # two time blocks present (e.g. a 7-day-block test looked at on day 6),
    # every cluster has one arm for the whole view, so treated is collinear
    # with the cluster dummies: pinv would return a meaningless coefficient
    # with a too-small SE. Report "can't tell" instead (p = 1).
    if cells["day"].nunique() < 2 or bool(
        (cells.groupby("cluster_id", sort=False)["treated"].nunique() <= 1).all()
    ):
        return summarize(0.0, float("inf"), alpha)

    coef, se_coef = _ols_hc1_first(cells)
    return summarize(coef / control_mean, se_coef / control_mean, alpha)


def _ols_hc1_first(cells: pd.DataFrame) -> tuple[float, float]:
    """OLS of outcome on treated + cluster and day fixed effects.

    Returns the treated coefficient and its HC1 (robust) standard error.
    Same result as statsmodels ``ols(...).fit(cov_type="HC1")``, ~10x faster.
    """
    y = cells["outcome"].to_numpy(dtype=float)
    cluster_codes = pd.factorize(cells["cluster_id"])[0]
    day_codes = pd.factorize(cells["day"])[0]
    n = len(y)
    x = np.column_stack(
        [
            np.ones(n),
            cells["treated"].to_numpy(dtype=float),
            np.eye(cluster_codes.max() + 1)[cluster_codes][:, 1:],
            np.eye(day_codes.max() + 1)[day_codes][:, 1:],
        ]
    )
    xtx_inv = np.linalg.pinv(x.T @ x)
    beta = xtx_inv @ (x.T @ y)
    resid = y - x @ beta
    k = x.shape[1]
    meat = (x * resid[:, None] ** 2).T @ x
    cov = xtx_inv @ meat @ xtx_inv * n / (n - k)
    return float(beta[1]), float(np.sqrt(cov[1, 1]))
