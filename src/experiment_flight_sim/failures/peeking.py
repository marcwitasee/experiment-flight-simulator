"""Peeking: the analyst checks results repeatedly and stops at the first win.

The data is untouched; ``looks`` tells the engine on which days to test. The
result counts as significant if any look has p < alpha, which inflates the
false-positive rate well above 5%.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

INTENSITY_KEY = "peek_daily"
GRAIN = "cluster"
# Looks start after the first week, when dashboards usually appear.
FIRST_LOOK_DAY = 6


def looks(spec: dict) -> list[int]:
    """Evenly spaced check-in days; ``peek_daily`` is the number of looks."""
    days = int(spec["days"])
    n_looks = int(spec.get(INTENSITY_KEY, 7))
    if n_looks <= 1:
        return [days - 1]
    first = min(FIRST_LOOK_DAY, days - 1)
    return sorted({int(round(d)) for d in np.linspace(first, days - 1, n_looks)})


def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    return data.copy()
