"""Helpers shared by failure modules."""

from __future__ import annotations

import pandas as pd


def realized_lift(data: pd.DataFrame) -> float:
    """Relative lift actually applied to treated rows (0 under the null).

    Read from the data, not the spec, so null runs (true effect 0) see 0.
    """
    treated = data["treated"].to_numpy() == 1
    if not treated.any():
        return 0.0
    rate = data["rate"].to_numpy()[treated]
    base = data["base_rate"].to_numpy()[treated]
    return float(rate.sum() / base.sum() - 1.0)
