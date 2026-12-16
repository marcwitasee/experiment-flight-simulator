"""Synthetic data generator for the simulation engine.

Each row is a (unit or cluster) x (time bin) with the expected outcome total
under control (``base_rate``). Because a sum of Poisson counts is Poisson with
the summed rate, simulating one total per row gives exactly the same
statistics as simulating every unit-day, at a fraction of the cost.

Grain is chosen by the engine:

- ``"unit"``: one row per unit per time bin (``n_units`` = 1).
- ``"cluster"``: one row per cluster per time bin; ``unit_id`` is -1 and
  ``n_units`` counts the units in the cluster.

Time bins are given by ``bin_edges`` (day boundaries, e.g. ``[0, 7, 28]``);
the default is one bin for the whole test. ``day`` is the first day of a bin
and ``n_days`` its length.

Pipeline:
    generate_data -> design.assign -> apply_effect -> failure.apply
    -> draw_outcomes -> design.estimate
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

# How much units differ from each other (gamma shape; lower = more spread).
UNIT_SHAPE = 2.0
# How much clusters (regions, accounts) differ: sd of the log multiplier.
CLUSTER_SD = 0.15
# Weekly pattern, Monday first; averages to 1.
DAY_OF_WEEK = np.array([0.9, 0.9, 0.95, 1.0, 1.1, 1.15, 1.0])
DAY_OF_WEEK = DAY_OF_WEEK / DAY_OF_WEEK.mean()

GRAINS = ("unit", "cluster")


def _bins(days: int, bin_edges: Sequence[int] | None) -> tuple[np.ndarray, np.ndarray]:
    edges = sorted({0, days, *(int(e) for e in (bin_edges or ()) if 0 < int(e) < days)})
    starts = np.array(edges[:-1])
    lengths = np.diff(edges)
    return starts, lengths


def generate_data(
    spec: dict,
    rng: np.random.Generator,
    grain: str = "unit",
    bin_edges: Sequence[int] | None = None,
) -> pd.DataFrame:
    """Rows before treatment: unit_id, cluster_id, day, n_days, n_units, base_rate.

    ``spec['baseline']`` is the mean outcome per unit per day (intake converts
    whatever period the user gave); ``base_rate`` is the expected total for
    the row (all its units, all its days).
    """
    if grain not in GRAINS:
        raise ValueError(f"grain must be one of {GRAINS}")
    n_units = int(spec["n_users"])
    n_clusters = int(spec["n_regions"])
    days = int(spec["days"])
    daily_mean = float(spec["baseline"])

    cluster_of_unit = rng.integers(0, n_clusters, size=n_units)
    cluster_mult = np.exp(rng.normal(0.0, CLUSTER_SD, size=n_clusters))
    cluster_mult /= cluster_mult.mean()
    unit_mult = rng.gamma(UNIT_SHAPE, 1.0 / UNIT_SHAPE, size=n_units)
    unit_rate = daily_mean * unit_mult * cluster_mult[cluster_of_unit]

    starts, lengths = _bins(days, bin_edges)
    week = DAY_OF_WEEK[np.arange(days) % 7]
    bin_weight = np.array([week[s : s + n].sum() for s, n in zip(starts, lengths, strict=True)])
    n_bins = len(starts)

    if grain == "unit":
        row_rate = unit_rate
        row_cluster = cluster_of_unit
        row_unit = np.arange(n_units)
        row_size = np.ones(n_units, dtype=np.int64)
    else:
        row_rate = np.bincount(cluster_of_unit, weights=unit_rate, minlength=n_clusters)
        row_cluster = np.arange(n_clusters)
        row_unit = np.full(n_clusters, -1)
        row_size = np.bincount(cluster_of_unit, minlength=n_clusters)

    n_rows = len(row_rate)
    return pd.DataFrame(
        {
            "unit_id": np.repeat(row_unit, n_bins),
            "cluster_id": np.repeat(row_cluster, n_bins),
            "day": np.tile(starts, n_rows),
            "n_days": np.tile(lengths, n_rows),
            "n_units": np.repeat(row_size, n_bins),
            "base_rate": np.repeat(row_rate, n_bins) * np.tile(bin_weight, n_rows),
        }
    )


def apply_effect(data: pd.DataFrame, true_effect: float) -> pd.DataFrame:
    """Add ``rate``: base rate lifted by the relative true effect when treated."""
    out = data.copy()
    out["rate"] = out["base_rate"] * (1.0 + true_effect * out["treated"])
    return out


def draw_outcomes(data: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Add ``outcome``: Poisson count of orders from ``rate``."""
    out = data.copy()
    out["outcome"] = rng.poisson(out["rate"].to_numpy())
    return out
