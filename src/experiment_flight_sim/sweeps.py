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
from experiment_flight_sim.validation import pass_limits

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
    "sd_estimate",
    "true_effect",
    "breaks",
    "reasons",
    "note",
)


def break_reasons(row: Mapping[str, object], n_runs: int) -> list[str]:
    """Why a sweep row counts as broken: the pass rule, widened for MC noise.

    The false-positive and coverage limits come from ``pass_limits(n_runs)``
    (5% / 95% ± 2 Monte Carlo standard errors) instead of the 500-run
    validation bands. The bias limit also widens by the row's own Monte Carlo
    noise when ``sd_estimate`` and ``true_effect`` are present (a low-power
    design like geo is noisy, not broken). Rows with NaN metrics (a design
    that cannot run this spec) never break.
    """
    limits = pass_limits(
        n_runs,
        sd_estimate=row.get("sd_estimate"),
        true_effect=row.get("true_effect"),
    )
    bias = float(row["bias_pct"])
    fpr = float(row["false_positive_rate"])
    coverage = float(row["ci_coverage"])
    reasons: list[str] = []
    if np.isfinite(bias) and abs(bias) >= limits["bias_max_pct"]:
        reasons.append("bias")
    if np.isfinite(fpr) and fpr > limits["fpr_max"]:
        reasons.append("false positives")
    if np.isfinite(coverage) and coverage < limits["coverage_min"]:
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
    base = {
        "design": design,
        "failure": failure,
        "param": param,
        "intensity": float(value),
    }
    try:
        metrics = cell_metrics(
            REAL_DESIGNS[design], REAL_FAILURES[failure], full_spec, n_runs, rng
        )
    except ValueError as exc:
        # A design can refuse an impossible spec (e.g. switchback with fewer
        # than 2 regions). The row counts as "can't run", not "breaks".
        return {
            **base,
            "bias_pct": float("nan"),
            "false_positive_rate": float("nan"),
            "power": float("nan"),
            "ci_coverage": float("nan"),
            "sd_estimate": float("nan"),
            "true_effect": float(full_spec["true_effect"]),
            "breaks": False,
            "reasons": [],
            "note": str(exc),
        }
    reasons = break_reasons(metrics, n_runs)
    return {
        **base,
        "bias_pct": round(metrics["bias_pct"], 2),
        "false_positive_rate": round(metrics["false_positive_rate"], 4),
        "power": round(metrics["power"], 4),
        "ci_coverage": round(metrics["ci_coverage"], 4),
        "sd_estimate": round(metrics["sd_estimate"], 6),
        "true_effect": metrics["true_effect"],
        "breaks": bool(reasons),
        "reasons": reasons,
        "note": "",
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
    when the design never breaks (or only the top point does).
    """
    rows = table.sort_values("intensity").to_dict("records")
    broken_at = [bool(row["breaks"]) for row in rows]
    if len(rows) < 2 or not all(broken_at[-2:]):
        return {"threshold": None, "reasons": []}
    start = len(rows) - 2
    while start > 0 and broken_at[start - 1]:
        start -= 1
    row = rows[start]
    return {"threshold": float(row["intensity"]), "reasons": list(row["reasons"])}


def sweep_summary(table: pd.DataFrame) -> list[dict[str, object]]:
    """Compact JSON-safe break-even summary for the Recommend step."""
    summary: list[dict[str, object]] = []
    for (failure, design), group in table.groupby(["failure", "design"], sort=False):
        result = break_even(group)
        summary.append(
            {
                "design": design,
                "failure": failure,
                "param": str(group["param"].iloc[0]),
                "intensities": [float(v) for v in group["intensity"]],
                "breaks_at": result["threshold"],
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

    Returns one row per block length (block_days, bias_pct, power, ci_coverage,
    false_positive_rate, sd_estimate, true_effect, note), the recommended
    block length — the shortest unbiased one, or the least-biased one when
    every option is biased — and ``None`` or a note. The note is a washout
    suggestion in the biased fallback case, or the design's own refusal message
    when it cannot run the spec at all (then ``best`` is None). "Unbiased" is
    judged against ``pass_limits`` widened by each row's own Monte Carlo noise
    (``sd_estimate``).
    """
    rows = []
    for block in block_options:
        rng = np.random.default_rng([seed, block])
        try:
            m = cell_metrics(
                switchback, carryover, {**spec, "block_days": block}, n_runs, rng
            )
        except ValueError as exc:
            # The design refused the spec (e.g. fewer than 2 regions): record
            # the reason on the row instead of raising, like _sweep_row.
            rows.append(
                {
                    "block_days": block,
                    "bias_pct": float("nan"),
                    "power": float("nan"),
                    "ci_coverage": float("nan"),
                    "false_positive_rate": float("nan"),
                    "sd_estimate": float("nan"),
                    "true_effect": float(spec.get("true_effect", float("nan"))),
                    "note": str(exc),
                }
            )
            continue
        rows.append(
            {
                "block_days": block,
                "bias_pct": m["bias_pct"],
                "power": m["power"],
                "ci_coverage": m["ci_coverage"],
                "false_positive_rate": m["false_positive_rate"],
                "sd_estimate": m["sd_estimate"],
                "true_effect": m["true_effect"],
                "note": "",
            }
        )
    table = pd.DataFrame(rows)
    within = [
        abs(float(bias))
        < pass_limits(n_runs, sd, true_effect)["bias_max_pct"]
        for bias, sd, true_effect in zip(
            table["bias_pct"], table["sd_estimate"], table["true_effect"], strict=True
        )
    ]
    ok = table[within]
    if len(ok):
        return table, int(ok["block_days"].min()), None
    finite = table[table["bias_pct"].notna()]
    if finite.empty:
        message = next((str(n) for n in table["note"] if str(n)), "can't run with this setup")
        return table, None, message
    least_biased = finite.loc[finite["bias_pct"].abs().idxmin()]
    return table, int(least_biased["block_days"]), WASHOUT_NOTE
