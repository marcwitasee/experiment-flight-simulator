"""Simulation engine entry point.

Cells whose design and failure plug-ins exist (see ``REAL_DESIGNS`` and
``REAL_FAILURES``) run the real Monte Carlo engine. Every other cell still
returns the Day 1 stub's placeholder numbers, which keep the contract shape and
move in the directions the real engine should. ``is_simulated`` tells the UI
which is which.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import numpy as np
import pandas as pd

from experiment_flight_sim.designs import cuped, geo, switchback, user_level
from experiment_flight_sim.engine import cell_metrics
from experiment_flight_sim.failures import carryover, peeking, spillover, srm
from experiment_flight_sim.intake import SIMULATION_DEFAULTS

_LOG = logging.getLogger(__name__)


def _available_cpus() -> int:
    """CPUs this process may actually use (containers may expose fewer)."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1


# Rough peak memory of one spawned worker (it re-imports the thin app.py
# launcher plus the simulation libraries, but not Streamlit). Used to size the
# pool inside a memory-capped container: Streamlit Community Cloud gives an app
# ~1 GB, so spawning one worker per CPU got the server OOM-killed mid-run.
WORKER_MEMORY_MB = 220


def _memory_headroom_mb() -> int | None:
    """Free memory in this container's cgroup v2 budget, or None if unknown."""
    try:
        with open("/sys/fs/cgroup/memory.max") as handle:
            limit = handle.read().strip()
        with open("/sys/fs/cgroup/memory.current") as handle:
            used = int(handle.read().strip())
    except (OSError, ValueError):
        return None
    if limit == "max":
        return None
    try:
        limit_bytes = int(limit)
    except ValueError:
        return None
    return max(0, (limit_bytes - used) // (1024 * 1024))


def _default_jobs(n_cells: int) -> int:
    """Worker count capped by CPU count and, in a cgroup, by free memory."""
    jobs = min(_available_cpus(), n_cells)
    headroom = _memory_headroom_mb()
    if headroom is not None:
        jobs = min(jobs, max(1, headroom // WORKER_MEMORY_MB))
    return max(1, jobs)

DESIGNS: tuple[str, ...] = ("user_level", "switchback", "geo", "cuped")
FAILURES: tuple[str, ...] = ("none", "spillover", "srm", "peeking", "novelty", "carryover")

# Failures shown in the app's results grid. ``novelty`` is cut (no plug-in);
# ``srm`` stays a module but leaves the grid: it breaks every design the same
# way, so the app shows it as a guardrails note instead. The app runs these
# only; ``run_simulation`` still accepts every name in FAILURES.
GRID_FAILURES: tuple[str, ...] = ("none", "spillover", "peeking", "carryover")

RESULT_COLUMNS: tuple[str, ...] = (
    "design",
    "failure",
    "n_runs",
    "true_effect",
    "mean_estimate",
    "bias_pct",
    "false_positive_rate",
    "power",
    "ci_coverage",
    "sd_estimate",
    "runtime_s",
    "note",
)

# Plausible power by design for the +3% default effect (fake, stub only).
# cuped is a real design now (all engine failures have plug-ins), so it has no
# stub entry: a stub cell for it (only reachable with the cut ``novelty``
# failure) returns NaN metrics plus a note instead of made-up numbers.
_BASE_POWER = {"user_level": 0.86, "switchback": 0.62, "geo": 0.41}
# Fraction of the true effect a design recovers when nothing goes wrong.
_BASE_RECOVERY = {"user_level": 1.0, "switchback": 0.98, "geo": 0.96}


def _validate_inputs(
    spec: Mapping[str, object],
    designs: Sequence[str],
    failures: Sequence[str],
    n_runs: int,
) -> None:
    if not isinstance(spec, Mapping):
        raise TypeError("spec must be a mapping")
    unknown_designs = sorted(set(designs) - set(DESIGNS))
    if unknown_designs:
        raise ValueError(f"unknown design(s): {unknown_designs}; expected {DESIGNS}")
    unknown_failures = sorted(set(failures) - set(FAILURES))
    if unknown_failures:
        raise ValueError(f"unknown failure mode(s): {unknown_failures}; expected {FAILURES}")
    if n_runs <= 0:
        raise ValueError("n_runs must be positive")


def _cell_row(
    design: str,
    failure: str,
    spec: Mapping[str, object],
    n_runs: int,
    seed: int,
    design_index: int,
    failure_index: int,
) -> dict[str, object]:
    """Fake but directionally plausible result for one (design, failure) cell."""
    rng = np.random.default_rng([seed, design_index, failure_index])

    true_effect = float(spec.get("true_effect", 0.03))
    n_regions = int(spec.get("n_regions", SIMULATION_DEFAULTS["n_regions"]))
    if design not in _BASE_POWER:
        # A real-only design (cuped) has no placeholder numbers. The stub path
        # is only reachable through the cut ``novelty`` failure, so say so
        # instead of inventing numbers or crashing on the missing stub entry.
        return {
            "design": design,
            "failure": failure,
            "n_runs": int(n_runs),
            "true_effect": true_effect,
            "mean_estimate": float("nan"),
            "bias_pct": float("nan"),
            "false_positive_rate": float("nan"),
            "power": float("nan"),
            "ci_coverage": float("nan"),
            "sd_estimate": float("nan"),
            "runtime_s": round(float(n_runs * rng.uniform(0.002, 0.008)), 2),
            "note": f"{design} has no placeholder numbers; use a simulated failure mode",
        }
    if design == "geo" and n_regions < 2:
        # Only reachable for placeholder failures (novelty): geo is real for
        # the engine failures, but placeholder numbers for an impossible setup
        # (one region: no cluster comparison is possible) would still mislead.
        return {
            "design": design,
            "failure": failure,
            "n_runs": int(n_runs),
            "true_effect": true_effect,
            "mean_estimate": float("nan"),
            "bias_pct": float("nan"),
            "false_positive_rate": float("nan"),
            "power": float("nan"),
            "ci_coverage": float("nan"),
            "runtime_s": round(float(n_runs * rng.uniform(0.002, 0.008)), 2),
            "note": "geo needs at least 2 regions or groups",
        }
    recovery = _BASE_RECOVERY[design]
    power = _BASE_POWER[design]
    fpr = 0.05
    coverage = 0.95

    if failure == "spillover":
        leak = float(spec.get("spillover_leak", 0.30))
        # Contamination is strong for user-level, mild for clustered designs.
        contamination = leak if design == "user_level" else leak * 0.15
        recovery *= 1.0 - contamination
        coverage = 0.95 - 0.4 * contamination
        power -= 0.25 * contamination
    elif failure == "srm":
        loss = float(spec.get("srm_loss", 0.05))
        fpr += 0.5 * loss
        recovery *= 1.0 - 0.3 * loss
    elif failure == "peeking":
        looks = float(spec.get("peek_daily", 28))
        fpr += min(0.20, 0.005 * looks)
    elif failure == "novelty":
        mult = float(spec.get("novelty_mult", 3.0))
        # Averaged over the run, the inflated early effect biases upward.
        recovery *= 1.0 + 0.1 * (mult - 1.0)
        power += 0.02
    elif failure == "carryover":
        carry = float(spec.get("carryover", 0.50))
        # Only designs that reuse units across periods are affected.
        if design == "switchback":
            recovery *= 1.0 + 0.1 * carry
            coverage -= 0.05 * carry
        else:
            recovery *= 1.0 + 0.02 * carry

    mean_estimate = true_effect * recovery * (1.0 + rng.normal(0.0, 0.01))
    # Mirror the real engine's zero-effect guard (engine.cell_metrics): with no
    # true effect, bias is undefined — NaN, not a ZeroDivisionError.
    bias_pct = (
        float("nan")
        if true_effect == 0
        else (mean_estimate - true_effect) / true_effect * 100.0
    )

    return {
        "design": design,
        "failure": failure,
        "n_runs": int(n_runs),
        "true_effect": true_effect,
        "mean_estimate": round(float(mean_estimate), 6),
        "bias_pct": round(float(bias_pct), 2),
        "false_positive_rate": round(float(np.clip(fpr + rng.normal(0.0, 0.005), 0.0, 1.0)), 4),
        "power": round(float(np.clip(power + rng.normal(0.0, 0.01), 0.0, 1.0)), 4),
        "ci_coverage": round(float(np.clip(coverage + rng.normal(0.0, 0.005), 0.0, 1.0)), 4),
        "sd_estimate": float("nan"),
        "runtime_s": round(float(n_runs * rng.uniform(0.002, 0.008)), 2),
        "note": "",
    }


# Cells the real engine can simulate. Everything else still returns the stub's
# placeholder numbers until its plug-in lands; see ``is_simulated``.
REAL_DESIGNS = {
    "user_level": user_level,
    "switchback": switchback,
    "geo": geo,
    "cuped": cuped,
}
REAL_FAILURES: dict[str, object] = {
    "none": None,
    "spillover": spillover,
    "srm": srm,
    "peeking": peeking,
    "carryover": carryover,
}


def is_simulated(design: str, failure: str) -> bool:
    """True if the cell comes from the real engine, False if it is a placeholder."""
    return design in REAL_DESIGNS and failure in REAL_FAILURES


def _real_cell_row(
    design: str, failure: str, spec: Mapping[str, object], n_runs: int, seed: int
) -> dict[str, object]:
    """Real Monte Carlo result for one cell, seeded by the cell's names."""
    full_spec = {**SIMULATION_DEFAULTS, **spec}
    rng = np.random.default_rng([seed, DESIGNS.index(design), FAILURES.index(failure)])
    start = time.perf_counter()
    try:
        metrics = cell_metrics(
            REAL_DESIGNS[design], REAL_FAILURES[failure], full_spec, n_runs, rng
        )
    except ValueError as exc:
        # A design can refuse an impossible spec (e.g. switchback with fewer
        # than 2 time blocks). Return NaN metrics plus its message so the app
        # shows the reason instead of crashing.
        return {
            "design": design,
            "failure": failure,
            "n_runs": int(n_runs),
            "true_effect": float(full_spec["true_effect"]),
            "mean_estimate": float("nan"),
            "bias_pct": float("nan"),
            "false_positive_rate": float("nan"),
            "power": float("nan"),
            "ci_coverage": float("nan"),
            "sd_estimate": float("nan"),
            "runtime_s": round(time.perf_counter() - start, 2),
            "note": str(exc),
        }
    return {
        "design": design,
        "failure": failure,
        "n_runs": int(n_runs),
        "true_effect": metrics["true_effect"],
        "mean_estimate": round(metrics["mean_estimate"], 6),
        "bias_pct": round(metrics["bias_pct"], 2),
        "false_positive_rate": round(metrics["false_positive_rate"], 4),
        "power": round(metrics["power"], 4),
        "ci_coverage": round(metrics["ci_coverage"], 4),
        "sd_estimate": round(metrics["sd_estimate"], 6),
        "runtime_s": round(time.perf_counter() - start, 2),
        "note": "",
    }


def run_simulation(
    spec: dict,
    designs: list[str],
    failures: list[str],
    n_runs: int = 500,
    seed: int = 42,
) -> pd.DataFrame:
    """One row per (design, failure) cell.

    Parameters
    ----------
    spec:
        Experiment settings. Recognised keys: ``n_users``, ``n_regions``,
        ``days``, ``baseline``, ``true_effect``, ``split``, ``spillover_leak``,
        ``srm_loss``, ``peek_daily``, ``novelty_mult``, ``novelty_half_life``,
        ``carryover``, ``pre_days``. Missing keys fall back to the spec
        defaults.
    designs:
        Any of ``user_level``, ``switchback``, ``geo``, ``cuped``.
    failures:
        Any of ``none``, ``spillover``, ``srm``, ``peeking``, ``novelty``,
        ``carryover``.
    n_runs:
        Monte Carlo runs per cell.
    seed:
        Seed for reproducible results.

    Returns
    -------
    pandas.DataFrame
        Columns: ``design``, ``failure``, ``n_runs``, ``true_effect``,
        ``mean_estimate``, ``bias_pct``, ``false_positive_rate``, ``power``,
        ``ci_coverage``, ``sd_estimate``, ``runtime_s``, ``note``.
        ``sd_estimate`` is the spread of the per-run estimates (NaN for stub
        cells); ``note`` is empty for normal cells, and when a design refuses
        an impossible spec the cell's metrics are NaN and ``note`` carries the
        reason.
    """
    _validate_inputs(spec, designs, failures, n_runs)

    cells = [
        (design_index, failure_index, design, failure)
        for design_index, design in enumerate(designs)
        for failure_index, failure in enumerate(failures)
    ]
    jobs = [(di, fi, d, f, dict(spec), n_runs, seed) for di, fi, d, f in cells]

    # Real cells are seeded independently (see _real_cell_row), so running them
    # in parallel gives the same numbers as the sequential loop. Cells are
    # GIL-bound (pandas), so use processes; "spawn" is safe with NumPy's
    # Accelerate BLAS on macOS (fork segfaults after the parent uses linalg).
    # Spawn workers re-import the app script as __mp_main__, which is why
    # app.py guards its UI with ``if __name__ == "__main__": main()``. If the
    # pool breaks anyway (a worker OOM-killed, say), log and fall back to
    # sequential so callers get correct results, only slower. EFS_JOBS=1
    # forces sequential. Below MIN_POOL_RUNS per cell (tests, small checks)
    # process startup would cost more than it saves, so those run inline.
    MIN_POOL_RUNS = 100
    n_real_cells = sum(1 for _, _, d, f in cells if is_simulated(d, f))
    n_jobs = int(os.environ.get("EFS_JOBS", "0")) or _default_jobs(n_real_cells or 1)
    if n_jobs > 1 and n_real_cells > 1 and n_runs >= MIN_POOL_RUNS:
        ctx = multiprocessing.get_context("spawn")
        try:
            with ProcessPoolExecutor(max_workers=n_jobs, mp_context=ctx) as pool:
                rows = list(pool.map(_run_cell, jobs))
        except BrokenProcessPool:
            _LOG.warning(
                "simulation worker pool broke; rerunning cells sequentially",
                exc_info=True,
            )
            rows = [_run_cell(job) for job in jobs]
    else:
        rows = [_run_cell(job) for job in jobs]
    return pd.DataFrame(rows, columns=list(RESULT_COLUMNS))


def _run_cell(args: tuple) -> dict[str, object]:
    """Top-level so a process pool can pickle it."""
    design_index, failure_index, design, failure, spec, n_runs, seed = args
    if is_simulated(design, failure):
        return _real_cell_row(design, failure, spec, n_runs, seed)
    return _cell_row(design, failure, spec, n_runs, seed, design_index, failure_index)
