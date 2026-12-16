"""Sweeps that sit on top of the engine without changing the contract.

``sweep_block_days`` answers "how long should switchback blocks be?" when the
treatment effect lingers (carryover): it simulates several block lengths and
recommends the shortest one whose bias stays under 5% of the true effect.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from experiment_flight_sim.designs import switchback
from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.failures import carryover
from experiment_flight_sim.validation import MAX_ABS_BIAS_PCT

BLOCK_OPTIONS = (1, 2, 3, 7)


def sweep_block_days(
    spec: dict,
    block_options: tuple[int, ...] = BLOCK_OPTIONS,
    n_runs: int = 200,
    seed: int = 42,
) -> tuple[pd.DataFrame, int | None]:
    """Switchback x carryover for each block length.

    Returns one row per block length (block_days, bias_pct, power, ci_coverage,
    false_positive_rate) and the recommended block length, or None if every
    option is biased.
    """
    rows = []
    for block in block_options:
        rng = np.random.default_rng([seed, block])
        m = cell_metrics(switchback, carryover, {**spec, "block_days": block}, n_runs, rng)
        rows.append(
            {
                "block_days": block,
                "bias_pct": m["bias_pct"],
                "power": m["power"],
                "ci_coverage": m["ci_coverage"],
                "false_positive_rate": m["false_positive_rate"],
            }
        )
    table = pd.DataFrame(rows)
    ok = table[table["bias_pct"].abs() < MAX_ABS_BIAS_PCT]
    best = int(ok["block_days"].min()) if len(ok) else None
    return table, best
