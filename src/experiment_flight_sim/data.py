"""Synthetic data generator for the simulation engine.

Builds one row per unit per day with the expected outcome under control
(``base_rate``). Treatment, failure modes and the random outcome draw happen
later in the pipeline:

    generate_data -> design.assign -> apply_effect -> failure.apply
    -> draw_outcomes -> design.estimate
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# How much units differ from each other (gamma shape; lower = more spread).
UNIT_SHAPE = 2.0
# How much clusters (regions, accounts) differ: sd of the log multiplier.
CLUSTER_SD = 0.15
# Weekly pattern, Monday first; averages to 1.
DAY_OF_WEEK = np.array([0.9, 0.9, 0.95, 1.0, 1.1, 1.15, 1.0])
DAY_OF_WEEK = DAY_OF_WEEK / DAY_OF_WEEK.mean()


def generate_data(spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    """One row per unit per day, before treatment.

    Columns: ``unit_id``, ``cluster_id``, ``day``, ``base_rate`` (expected
    daily outcome under control). ``spec['baseline']`` is per unit per week.
    """
    n_units = int(spec["n_users"])
    n_clusters = int(spec["n_regions"])
    days = int(spec["days"])
    daily_mean = float(spec["baseline"]) / 7.0

    cluster_of_unit = rng.integers(0, n_clusters, size=n_units)
    cluster_mult = np.exp(rng.normal(0.0, CLUSTER_SD, size=n_clusters))
    cluster_mult /= cluster_mult.mean()
    unit_mult = rng.gamma(UNIT_SHAPE, 1.0 / UNIT_SHAPE, size=n_units)

    unit_rate = daily_mean * unit_mult * cluster_mult[cluster_of_unit]

    day = np.tile(np.arange(days), n_units)
    unit_id = np.repeat(np.arange(n_units), days)
    base_rate = np.repeat(unit_rate, days) * DAY_OF_WEEK[day % 7]

    return pd.DataFrame(
        {
            "unit_id": unit_id,
            "cluster_id": cluster_of_unit[unit_id],
            "day": day,
            "base_rate": base_rate,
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
