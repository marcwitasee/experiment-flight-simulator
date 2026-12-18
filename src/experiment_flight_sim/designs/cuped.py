"""CUPED (Controlled-experiment Using Pre-Experiment Data): user-level test.

Randomization is the same as ``user_level``: each unit is split 50/50 once,
for the whole test. Each unit also has a pre-period outcome drawn before
treatment from the same unit-level heterogeneity (``unit_mult``), so it
predicts the test-period outcome but does not depend on treatment. The
estimate regresses the test-period total Y on the pre-period total X, pools the
slope theta = Cov(Y, X) / Var(X) across both arms, adjusts
Y_adj = Y - theta * (X - mean X), and compares the adjusted per-unit outcomes
as in ``user_level`` (relative lift + delta-method SE). Because Y and X are
both totals for the same unit, the adjustment is scale-free and removes the
between-unit variance that X explains, giving more power at the same sample
size. It does not fix interference: spillover biases it like ``user_level``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from experiment_flight_sim.designs.user_level import relative_lift, summarize

# Needs one row per unit; one time bin for the whole test is enough.
GRAIN = "unit"


def time_edges(spec: dict) -> list[int]:
    """Day boundaries this design needs (none beyond the whole test)."""
    return []


def assign(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> np.ndarray:
    """0/1 treatment per row; every row of a unit gets the same arm.

    Also adds ``pre_outcome`` to ``data``: a pre-period count per unit drawn
    from the unit's pre-period expected rate (test-period base rate scaled to
    ``spec.get("pre_days", spec["days"])`` days) before treatment is assigned.
    It depends only on the unit's own heterogeneity, never on ``treated``, so
    treatment and failures cannot change it.
    """
    units = data["unit_id"].to_numpy()
    n_units = int(units.max()) + 1
    days = float(spec["days"])
    pre_days = float(spec.get("pre_days", days))
    # Expected total over the test per unit, scaled back to the pre-period.
    test_rate = np.bincount(
        units, weights=data["base_rate"].to_numpy(dtype=float), minlength=n_units
    )
    pre_rate = test_rate * (pre_days / days)
    pre_outcome = rng.poisson(pre_rate)
    data["pre_outcome"] = pre_outcome[units]

    split = float(spec.get("split", 0.5))
    unit_treated = (rng.random(n_units) < split).astype(np.int8)
    return unit_treated[units]


def estimate(data: pd.DataFrame, alpha: float = 0.05) -> dict:
    """Keys: effect, se, ci_low, ci_high, p_value (effect is relative lift).

    Per unit: Y = total test-period outcome, X = pre-period outcome. Pooled
    theta = Cov(Y, X) / Var(X) across both arms; Y_adj = Y - theta (X - mean X).
    """
    units = data["unit_id"].to_numpy()
    n_units = int(units.max()) + 1
    y = np.bincount(
        units, weights=data["outcome"].to_numpy(dtype=float), minlength=n_units
    )
    x = np.zeros(n_units, dtype=float)
    x[units] = data["pre_outcome"].to_numpy(dtype=float)
    t = np.zeros(n_units, dtype=bool)
    t[units] = data["treated"].to_numpy() == 1
    present = np.bincount(units, minlength=n_units) > 0
    y, x, t = y[present], x[present], t[present]

    if len(y) > 1:
        x_var = x.var(ddof=1)
        if x_var > 0:
            theta = float(np.cov(y, x, ddof=1)[0, 1] / x_var)
            y = y - theta * (x - x.mean())
    effect, se = relative_lift(y[t], y[~t])
    return summarize(effect, se, alpha)
