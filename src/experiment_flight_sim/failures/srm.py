"""Sample ratio mismatch: some treated users silently drop out of the data.

The least active ``srm_loss`` share of treated users is lost (e.g. the new
version crashes for users on old phones, who also order less). The treated
group then looks better than it is, so the estimate is biased upward.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from experiment_flight_sim.data import UNIT_SHAPE

INTENSITY_KEY = "srm_loss"
# Works on cluster totals as well as on units.
GRAIN = "cluster"


def _mass_below(q: float) -> float:
    """Share of total activity held by the least active q of users (gamma)."""
    x_q = stats.gamma.ppf(q, UNIT_SHAPE)
    return float(stats.gamma.cdf(x_q, UNIT_SHAPE + 1))


def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    loss = float(spec.get(INTENSITY_KEY, 0.05))
    out = data.copy()
    if loss == 0.0:
        return out
    treated = out["treated"].to_numpy() == 1

    if (out["unit_id"] >= 0).all():
        # Unit rows: drop the least active treated units.
        unit_rate = out[treated].groupby("unit_id")["base_rate"].sum()
        cutoff = unit_rate.quantile(loss)
        lost = unit_rate.index[unit_rate <= cutoff]
        return out[~out["unit_id"].isin(lost)].reset_index(drop=True)

    # Cluster rows: remove those users' share of units and of activity.
    out.loc[treated, "n_units"] = np.round(out.loc[treated, "n_units"] * (1.0 - loss))
    out.loc[treated, "rate"] *= 1.0 - _mass_below(loss)
    return out
