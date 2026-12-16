"""Sweeps that sit on top of the engine without changing the contract.

``sweep_block_days`` answers "how long should switchback blocks be?" when the
treatment effect lingers (carryover): it simulates several block lengths and
recommends the shortest one whose bias stays under 5% of the true effect. When
no block length is unbiased it recommends the least-biased one and returns a
washout note instead.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from experiment_flight_sim.designs import switchback
from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.failures import carryover
from experiment_flight_sim.validation import MAX_ABS_BIAS_PCT

BLOCK_OPTIONS = (1, 2, 3, 7)

WASHOUT_NOTE = (
    "Some carryover remains at every block length; consider a washout "
    "(drop the first day of each block)."
)


def sweep_block_days(
    spec: dict,
    block_options: tuple[int, ...] = BLOCK_OPTIONS,
    n_runs: int = 200,
    seed: int = 42,
) -> tuple[pd.DataFrame, int, str | None]:
    """Switchback x carryover for each block length.

    Returns one row per block length (block_days, bias_pct, power, ci_coverage,
    false_positive_rate), the recommended block length — the shortest unbiased
    one, or the least-biased one when every option is biased — and ``None`` or
    a washout note for that fallback case.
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
    if len(ok):
        return table, int(ok["block_days"].min()), None
    least_biased = table.loc[table["bias_pct"].abs().idxmin()]
    return table, int(least_biased["block_days"]), WASHOUT_NOTE
