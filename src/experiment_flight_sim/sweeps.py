"""Sweeps that sit on top of the engine without changing the contract.

``sweep_block_days`` answers "how long should switchback blocks be?" when the
treatment effect lingers (carryover): it simulates several block lengths and
recommends the shortest one whose bias stays under 5% of the true effect. When
no block length is unbiased it recommends the least-biased one and returns a
washout note instead.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import numpy as np
import pandas as pd

from experiment_flight_sim.designs import switchback
from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.failures import carryover
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.simulation import (
    DESIGNS,
    FAILURES,
    REAL_DESIGNS,
    REAL_FAILURES,
    _default_jobs,
    is_simulated,
)
from experiment_flight_sim.validation import (
    COVERAGE_RANGE,
    FPR_RANGE,
    MAX_ABS_BIAS_PCT,
)

_LOG = logging.getLogger(__name__)

BLOCK_OPTIONS = (1, 2, 3, 7)

WASHOUT_NOTE = (
    "Some carryover remains at every block length; consider a washout "
    "(drop the first day of each block)."
)

# Failure mode -> (spec key, intensities to sweep). SRM stays out of the grid
# (guardrails note only) and novelty is cut, so neither is swept here.
# Spillover 0-50% matches the spec; peek_daily is the number of looks, not
# days; carryover is the share of the lift that lingers into the next day.
FAILURE_SWEEPS: dict[str, tuple[str, tuple[float, ...]]] = {
    "spillover": ("spillover_leak", (0.05, 0.1, 0.2, 0.3, 0.5)),
    "peeking": ("peek_daily", (2, 4, 7, 14, 28)),
    "carryover": ("carryover", (0.25, 0.5, 0.75)),
}

SWEEP_COLUMNS: tuple[str, ...] = (
    "design",
    "failure",
    "param",
    "intensity",
    "bias_pct",
    "false_positive_rate",
    "power",
    "ci_coverage",
    "breaks",
    "reasons",
)


def break_reasons(row: Mapping[str, object]) -> list[str]:
    """Why a sweep row counts as broken: the validation pass rule."""
    reasons: list[str] = []
    if abs(float(row["bias_pct"])) >= MAX_ABS_BIAS_PCT:
        reasons.append("bias")
    if float(row["false_positive_rate"]) > FPR_RANGE[1]:
        reasons.append("false positives")
    if float(row["ci_coverage"]) < COVERAGE_RANGE[0]:
        reasons.append("coverage")
    return reasons


def _sweep_row(args: tuple) -> dict[str, object]:
    """Top-level so a process pool can pickle it."""
    design, failure, spec, param, value, index, n_runs, seed = args
    full_spec = {**SIMULATION_DEFAULTS, **spec, param: value}
    di = DESIGNS.index(design)
    fi = FAILURES.index(failure)
    if value == SIMULATION_DEFAULTS.get(param):
        # Same seed as the grid cell so the default-intensity row matches it.
        rng = np.random.default_rng([seed, di, fi])
    else:
        rng = np.random.default_rng([seed, di, fi, index + 1])
    metrics = cell_metrics(
        REAL_DESIGNS[design], REAL_FAILURES[failure], full_spec, n_runs, rng
    )
    reasons = break_reasons(metrics)
    return {
        "design": design,
        "failure": failure,
        "param": param,
        "intensity": float(value),
        "bias_pct": round(metrics["bias_pct"], 2),
        "false_positive_rate": round(metrics["false_positive_rate"], 4),
        "power": round(metrics["power"], 4),
        "ci_coverage": round(metrics["ci_coverage"], 4),
        "breaks": bool(reasons),
        "reasons": reasons,
    }


def _sweep_jobs(
    spec: Mapping[str, object],
    designs: Sequence[str],
    failures: Sequence[str],
    n_runs: int,
    seed: int,
) -> list[tuple]:
    jobs: list[tuple] = []
    for failure in failures:
        if failure not in FAILURE_SWEEPS:
            continue
        param, values = FAILURE_SWEEPS[failure]
        for design in designs:
            if not is_simulated(design, failure):
                continue
            for index, value in enumerate(values):
                jobs.append(
                    (design, failure, dict(spec), param, value, index, n_runs, seed)
                )
    return jobs


def sweep_failure(
    spec: Mapping[str, object],
    design: str,
    failure: str,
    values: Sequence[float] | None = None,
    n_runs: int = 200,
    seed: int = 42,
) -> pd.DataFrame:
    """One design x failure swept across its failure intensity."""
    if failure not in FAILURE_SWEEPS:
        raise ValueError(
            f"failure mode {failure!r} has no sweep; expected {sorted(FAILURE_SWEEPS)}"
        )
    if not is_simulated(design, failure):
        raise ValueError(f"cell ({design!r}, {failure!r}) has no real engine plug-in")
    param, default_values = FAILURE_SWEEPS[failure]
    chosen = tuple(default_values if values is None else values)
    rows = [
        _sweep_row((design, failure, dict(spec), param, value, index, n_runs, seed))
        for index, value in enumerate(chosen)
    ]
    return pd.DataFrame(rows, columns=list(SWEEP_COLUMNS))


def sweep_cells(
    spec: Mapping[str, object],
    designs: Sequence[str],
    failures: Sequence[str],
    n_runs: int = 200,
    seed: int = 42,
) -> pd.DataFrame:
    """Every real design x failure pair in the grid, swept over intensities.

    Uses the same memory-capped process pool as ``run_simulation``; falls back
    to sequential if the pool breaks. ``none``/``srm``/``novelty`` have no
    intensity and are skipped.
    """
    jobs = _sweep_jobs(spec, designs, failures, n_runs, seed)
    if not jobs:
        return pd.DataFrame(columns=list(SWEEP_COLUMNS))
    min_pool_runs = 100
    n_jobs = int(os.environ.get("EFS_JOBS", "0")) or _default_jobs(len(jobs))
    if n_jobs > 1 and len(jobs) > 1 and n_runs >= min_pool_runs:
        ctx = multiprocessing.get_context("spawn")
        try:
            with ProcessPoolExecutor(max_workers=n_jobs, mp_context=ctx) as pool:
                rows = list(pool.map(_sweep_row, jobs))
        except BrokenProcessPool:
            _LOG.warning(
                "sweep worker pool broke; rerunning cells sequentially",
                exc_info=True,
            )
            rows = [_sweep_row(job) for job in jobs]
    else:
        rows = [_sweep_row(job) for job in jobs]
    return pd.DataFrame(rows, columns=list(SWEEP_COLUMNS))


def break_even(table: pd.DataFrame) -> dict[str, object]:
    """Smallest intensity at which a design breaks and stays broken.

    A single broken row surrounded by passing ones is Monte Carlo noise at the
    pass-rule boundary, not a break: the design must fail at the top intensity
    and at the intensity below it, and the threshold is the lowest intensity
    from which every higher intensity also fails. Returns ``threshold=None``
    when the design never breaks (or only the top point does); in the noisy
    case ``noisy_at`` names the first (and only) failing intensity, and is
    ``None`` when nothing broke at all.
    """
    rows = table.sort_values("intensity").to_dict("records")
    broken_at = [bool(row["breaks"]) for row in rows]
    if len(rows) < 2 or not all(broken_at[-2:]):
        noisy_at = (
            float(rows[broken_at.index(True)]["intensity"]) if any(broken_at) else None
        )
        return {"threshold": None, "reasons": [], "noisy_at": noisy_at}
    start = len(rows) - 2
    while start > 0 and broken_at[start - 1]:
        start -= 1
    row = rows[start]
    return {
        "threshold": float(row["intensity"]),
        "reasons": list(row["reasons"]),
        "noisy_at": None,
    }


_PARAM_DESCRIPTIONS: dict[str, str] = {
    "spillover_leak": "share of the lift leaking to control units",
    "peek_daily": "number of looks over the whole test (not per day)",
    "carryover": "share of the lift lingering into the next day",
}
_PARAM_LABELS = {
    "spillover_leak": lambda v: f"{float(v) * 100:g}% leak",
    "peek_daily": lambda v: f"{int(v)} looks",
    "carryover": lambda v: f"{float(v) * 100:g}% carryover",
}


def _intensity_label(param: str, value: float) -> str:
    label = _PARAM_LABELS.get(param)
    return label(value) if label else f"{value:g}"


def sweep_summary(table: pd.DataFrame) -> list[dict[str, object]]:
    """Compact JSON-safe break-even summary for the Recommend step.

    Intensities carry human labels and a plain description so the model does
    not misread a knob name (e.g. peek_daily is looks over the whole test, not
    looks per day).
    """
    summary: list[dict[str, object]] = []
    for (failure, design), group in table.groupby(["failure", "design"], sort=False):
        result = break_even(group)
        param = str(group["param"].iloc[0])
        values = [float(v) for v in group["intensity"]]
        threshold = result["threshold"]
        noisy_at = result.get("noisy_at")
        summary.append(
            {
                "design": design,
                "failure": failure,
                "param": param,
                "param_description": _PARAM_DESCRIPTIONS.get(param, param),
                "intensities": values,
                "intensity_labels": [_intensity_label(param, v) for v in values],
                "breaks_at": threshold,
                "breaks_at_label": (
                    _intensity_label(param, float(threshold))
                    if threshold is not None
                    else None
                ),
                "noisy_at": noisy_at,
                "noisy_at_label": (
                    _intensity_label(param, float(noisy_at))
                    if noisy_at is not None
                    else None
                ),
                "reasons": result["reasons"],
            }
        )
    return summary


def sweep_block_days(
    spec: dict,
    block_options: tuple[int, ...] = BLOCK_OPTIONS,
    n_runs: int = 200,
    seed: int = 42,
) -> tuple[pd.DataFrame, int | None, str | None]:
    """Switchback x carryover for each block length.

    Only block lengths that fit the test are simulated (days >= 2 x block).
    Returns one row per block length (block_days, bias_pct, power, ci_coverage,
    false_positive_rate), the recommended block length — the shortest unbiased
    one, or the least-biased one when every option is biased — and ``None`` or
    a washout note for that fallback case.
    """
    days = int(spec.get("days") or 28)
    feasible = tuple(b for b in block_options if days >= 2 * b)
    if not feasible:
        empty = pd.DataFrame(
            columns=["block_days", "bias_pct", "power", "ci_coverage", "false_positive_rate"]
        )
        return empty, None, "switchback needs at least 2 days"
    rows = []
    for block in feasible:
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
