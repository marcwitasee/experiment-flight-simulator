"""Carryover: the treatment effect lingers after a cluster switches to control.

On a control day, a cluster keeps ``carryover`` x the previous day's lift,
decaying geometrically (0.5 -> 50%, 25%, 12.5% ... of the effect on the
following days). Control looks better than it is, so a switchback with short
blocks underestimates the effect. Designs that never switch arms are unaffected.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from experiment_flight_sim.failures._common import realized_lift

INTENSITY_KEY = "carryover"
GRAIN = "cluster"


def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    carry = float(spec.get(INTENSITY_KEY, 0.50))
    out = data.copy()
    if carry == 0.0:
        return out
    lift = realized_lift(out)
    cells = out.groupby(["cluster_id", "day"])["treated"].max().unstack("day")
    treated = cells.to_numpy(dtype=float)
    # Lingering lift per (cluster, day): carry * yesterday's (lift or linger).
    linger = np.zeros_like(treated)
    for d in range(1, treated.shape[1]):
        prev = np.where(treated[:, d - 1] == 1, lift, linger[:, d - 1])
        linger[:, d] = np.where(treated[:, d] == 0, carry * prev, 0.0)
    linger_df = pd.DataFrame(linger, index=cells.index, columns=cells.columns).stack()
    extra = out.set_index(["cluster_id", "day"]).index.map(linger_df).to_numpy()
    out["rate"] *= 1.0 + np.nan_to_num(extra)
    return out
