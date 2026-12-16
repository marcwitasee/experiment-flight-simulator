"""Spillover: control units share part of the treatment effect.

Control units in a cluster that also has treated units (in the same time bin)
get ``spillover_leak`` x the treatment lift, e.g. drivers freed up by treated
customers serve control customers faster. With 30% leak, a user-level test
sees about 70% of the true effect. Designs that keep whole clusters in one arm
(switchback, geo) are protected.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from experiment_flight_sim.failures._common import realized_lift

INTENSITY_KEY = "spillover_leak"
# Works on cluster totals as well as on units.
GRAIN = "cluster"


def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    leak = float(spec.get(INTENSITY_KEY, 0.30))
    out = data.copy()
    if leak == 0.0:
        return out
    lift = realized_lift(out)
    has_treated = out.groupby(["cluster_id", "day"])["treated"].transform("max").to_numpy()
    exposed = (out["treated"].to_numpy() == 0) & (has_treated == 1)
    out.loc[exposed, "rate"] *= 1.0 + leak * lift
    return out
