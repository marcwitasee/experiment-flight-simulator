"""Sweeps that sit on top of the engine without changing the contract.

``sweep_block_days`` answers "how long should switchback blocks be?" when the
treatment effect lingers (carryover): it simulates the block lengths that give
every group at least 2 turns of each version and recommends the one with the
lowest bias. When even that length is biased it returns a washout note instead.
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
# A switchback length is only considered when every group gets at least this
# many turns of each version: 2 treated + 2 control turns = 4 time blocks.
TURNS_PER_VERSION = 2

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


def sweep_values(spec: Mapping[str, object], failure: str) -> tuple[float, ...]:
    """Intensities to test for ``failure`` under this spec (#12).

    Peeking never tests more looks than the test has days: a 21-day test
    cannot look 28 times, so intensities above ``days`` are dropped.
    """
    _, values = FAILURE_SWEEPS[failure]
    if failure == "peeking":
        days = int(spec.get("days") or SIMULATION_DEFAULTS["days"])
        return tuple(float(v) for v in values if float(v) <= days)
    return tuple(float(v) for v in values)


def _default_intensity(spec: Mapping[str, object], param: str) -> float:
    """The spec's value for a failure knob (the grid cell's intensity)."""
    value = spec.get(param, SIMULATION_DEFAULTS.get(param))
    return float(value)


def _grid_lookup(
    grid_results: pd.DataFrame | None,
) -> dict[tuple[str, str], dict[str, object]]:
    """Grid rows keyed by (design, failure); NaN rows are not reusable."""
    if grid_results is None or grid_results.empty:
        return {}
    lookup: dict[tuple[str, str], dict[str, object]] = {}
    for record in grid_results.to_dict("records"):
        if pd.isna(record.get("bias_pct")):
            continue
        lookup[(str(record["design"]), str(record["failure"]))] = record
    return lookup


def _sweep_row_from_grid(
    record: Mapping[str, object],
    design: str,
    failure: str,
    param: str,
    value: float,
    n_runs: int,
) -> dict[str, object]:
    """A sweep row built from the grid's default-intensity row (no re-simulation)."""
    reasons = break_reasons(record, n_runs)
    return {
        "design": design,
        "failure": failure,
        "param": param,
        "intensity": float(value),
        "bias_pct": round(float(record["bias_pct"]), 2),
        "false_positive_rate": round(float(record["false_positive_rate"]), 4),
        "power": round(float(record["power"]), 4),
        "ci_coverage": round(float(record["ci_coverage"]), 4),
        "sd_estimate": round(float(record.get("sd_estimate", float("nan"))), 6),
        "true_effect": float(record.get("true_effect", float("nan"))),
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
    skip_keys: set[tuple[str, str]] | None = None,
) -> list[tuple]:
    """Sweep points to simulate; (design, failure) in skip_keys skips the
    point that equals the spec's default intensity (the grid already ran it)."""
    jobs: list[tuple] = []
    for failure in failures:
        if failure not in FAILURE_SWEEPS:
            continue
        param = FAILURE_SWEEPS[failure][0]
        values = sweep_values(spec, failure)
        default = _default_intensity(spec, param)
        for design in designs:
            if not is_simulated(design, failure):
                continue
            for index, value in enumerate(values):
                if (
                    skip_keys
                    and (design, failure) in skip_keys
                    and float(value) == default
                ):
                    continue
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
    param = FAILURE_SWEEPS[failure][0]
    allowed = sweep_values(spec, failure)
    chosen = allowed if values is None else tuple(
        float(v) for v in values if failure != "peeking" or float(v) in allowed
    )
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
    grid_results: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Every real design x failure pair in the grid, swept over intensities.

    Sweep points equal to the spec's default intensity reuse the grid row in
    ``grid_results`` instead of simulating the same cell again. Uses the same
    memory-capped process pool as ``run_simulation``; falls back to sequential
    if the pool breaks. ``none``/``srm``/``novelty`` have no intensity and are
    skipped.
    """
    lookup = _grid_lookup(grid_results)
    reused: dict[tuple[str, str, float], dict[str, object]] = {}
    for failure in failures:
        if failure not in FAILURE_SWEEPS:
            continue
        param = FAILURE_SWEEPS[failure][0]
        values = sweep_values(spec, failure)
        default = _default_intensity(spec, param)
        for design in designs:
            if not is_simulated(design, failure):
                continue
            record = lookup.get((design, failure))
            if record is None:
                continue
            for value in values:
                if float(value) == default:
                    reused[(design, failure, float(value))] = _sweep_row_from_grid(
                        record, design, failure, param, value, n_runs
                    )
    skip_keys = {(design, failure) for design, failure, _ in reused}
    jobs = _sweep_jobs(spec, designs, failures, n_runs, seed, skip_keys=skip_keys)
    if not jobs and not reused:
        return pd.DataFrame(columns=list(SWEEP_COLUMNS))
    min_pool_runs = 100
    n_jobs = int(os.environ.get("EFS_JOBS", "0")) or _default_jobs(len(jobs))
    if n_jobs > 1 and len(jobs) > 1 and n_runs >= min_pool_runs:
        ctx = multiprocessing.get_context("spawn")
        try:
            with ProcessPoolExecutor(max_workers=n_jobs, mp_context=ctx) as pool:
                computed = list(pool.map(_sweep_row, jobs))
        except BrokenProcessPool:
            _LOG.warning(
                "sweep worker pool broke; rerunning cells sequentially",
                exc_info=True,
            )
            computed = [_sweep_row(job) for job in jobs]
    else:
        computed = [_sweep_row(job) for job in jobs]
    # Assemble rows in the original failure -> design -> intensity order.
    computed_iter = iter(computed)
    rows: list[dict[str, object]] = []
    for failure in failures:
        if failure not in FAILURE_SWEEPS:
            continue
        values = sweep_values(spec, failure)
        for design in designs:
            if not is_simulated(design, failure):
                continue
            for value in values:
                key = (design, failure, float(value))
                if key in reused:
                    rows.append(reused[key])
                else:
                    rows.append(next(computed_iter))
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
        if failure == "carryover" and design != "switchback":
            # Only a switchback varies treatment over time, so carryover is
            # neither plotted nor summarised for the other designs (#19).
            continue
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


def _block_row(args: tuple) -> dict[str, object]:
    """Top-level so a process pool can pickle it."""
    spec, block, n_runs, seed = args
    rng = np.random.default_rng([seed, block])
    try:
        m = cell_metrics(
            switchback, carryover, {**spec, "block_days": block}, n_runs, rng
        )
    except ValueError as exc:
        # The design refused the spec (e.g. fewer than 2 regions): record the
        # reason on the row instead of raising, like _sweep_row.
        return {
            "block_days": block,
            "bias_pct": float("nan"),
            "power": float("nan"),
            "ci_coverage": float("nan"),
            "false_positive_rate": float("nan"),
            "sd_estimate": float("nan"),
            "true_effect": float(spec.get("true_effect", float("nan"))),
            "note": str(exc),
        }
    return {
        "block_days": block,
        "bias_pct": m["bias_pct"],
        "power": m["power"],
        "ci_coverage": m["ci_coverage"],
        "false_positive_rate": m["false_positive_rate"],
        "sd_estimate": m["sd_estimate"],
        "true_effect": m["true_effect"],
        "note": "",
    }


def sweep_block_days(
    spec: dict,
    block_options: tuple[int, ...] = BLOCK_OPTIONS,
    n_runs: int = 200,
    seed: int = 42,
    grid_results: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, int | None, str | None]:
    """Switchback x carryover for each block length.

    Only block lengths that give every group at least ``TURNS_PER_VERSION``
    turns of each version are simulated: ``days // block >= 2 x 2`` (so 28 days
    tests 1, 2, 3 and 7 days; 21 days drops 7-day turns).
    When ``grid_results`` contains the switchback x carryover row and the grid
    ran at the default block length (1 day), that row is reused for block 1
    instead of simulating it again. Remaining block lengths run in the same
    memory-capped process pool as the grid (sequential below 100 runs or when
    only one worker is available).
    Returns one row per block length (block_days, bias_pct, power, ci_coverage,
    false_positive_rate, sd_estimate, true_effect, note), the recommended
    block length — the one with the lowest bias (smallest ``|bias_pct|``; ties
    go to the shorter length) — and ``None`` or a note. Judging bias inside a
    Monte Carlo noise band instead would let a clearly biased short block win
    just because its band is wide (#28). The note is a washout suggestion when
    even the picked length is outside ``pass_limits`` widened by its own Monte
    Carlo noise (``sd_estimate``), or the design's own refusal message when it
    cannot run the spec at all (then ``best`` is None).
    """
    days = int(spec.get("days") or 28)
    min_days = 2 * TURNS_PER_VERSION
    feasible = tuple(b for b in block_options if days // b >= min_days)
    if not feasible:
        empty = pd.DataFrame(
            columns=[
                "block_days",
                "bias_pct",
                "power",
                "ci_coverage",
                "false_positive_rate",
                "sd_estimate",
                "true_effect",
                "note",
            ]
        )
        return (
            empty,
            None,
            f"switchback needs at least {min_days} days "
            f"({TURNS_PER_VERSION} turns of each version)",
        )

    default_block = int(spec.get("block_days", switchback.BLOCK_DAYS))
    reused: dict[int, dict[str, object]] = {}
    record = _grid_lookup(grid_results).get(("switchback", "carryover"))
    if record is not None and default_block in feasible:
        reused[default_block] = {
            "block_days": default_block,
            "bias_pct": float(record["bias_pct"]),
            "power": float(record["power"]),
            "ci_coverage": float(record["ci_coverage"]),
            "false_positive_rate": float(record["false_positive_rate"]),
            "sd_estimate": float(record.get("sd_estimate", float("nan"))),
            "true_effect": float(record.get("true_effect", float("nan"))),
            "note": "",
        }

    jobs = [
        (dict(spec), block, n_runs, seed)
        for block in feasible
        if block not in reused
    ]
    min_pool_runs = 100
    n_jobs = int(os.environ.get("EFS_JOBS", "0")) or _default_jobs(len(jobs))
    if n_jobs > 1 and len(jobs) > 1 and n_runs >= min_pool_runs:
        ctx = multiprocessing.get_context("spawn")
        try:
            with ProcessPoolExecutor(max_workers=n_jobs, mp_context=ctx) as pool:
                computed = list(pool.map(_block_row, jobs))
        except BrokenProcessPool:
            _LOG.warning(
                "block-sweep worker pool broke; rerunning cells sequentially",
                exc_info=True,
            )
            computed = [_block_row(job) for job in jobs]
    else:
        computed = [_block_row(job) for job in jobs]
    computed_iter = iter(computed)
    rows = [
        reused[block] if block in reused else next(computed_iter)
        for block in feasible
    ]
    table = pd.DataFrame(rows)
    finite = table[table["bias_pct"].notna()]
    if finite.empty:
        message = next((str(n) for n in table["note"] if str(n)), "can't run with this setup")
        return table, None, message
    picked = finite.loc[finite["bias_pct"].abs().idxmin()]
    best = int(picked["block_days"])
    within_limit = abs(float(picked["bias_pct"])) < pass_limits(
        n_runs, picked.get("sd_estimate"), picked.get("true_effect")
    )["bias_max_pct"]
    return table, best, None if within_limit else WASHOUT_NOTE


def block_reason(table: pd.DataFrame | None, best_block: int | None) -> str:
    """One-line reason for the recommended block length, shown under the chart.

    Names the rule: lowest bias among the lengths tested, which are exactly
    those that give every group at least ``TURNS_PER_VERSION`` turns of each
    version. Empty when there is no recommendation.
    """
    if table is None or table.empty or best_block is None:
        return ""
    finite = table[table["bias_pct"].notna()]
    picked = finite[finite["block_days"].astype(int) == int(best_block)]
    if picked.empty:
        return ""
    bias = float(picked.iloc[0]["bias_pct"])
    lengths = ", ".join(str(int(b)) for b in table["block_days"])
    return (
        f"Recommended {int(best_block)}-day turns: lowest bias "
        f"(about {bias:.0f}% off the real effect) of the lengths tested "
        f"({lengths} days) — each gives every group at least "
        f"{TURNS_PER_VERSION} turns of each version."
    )
