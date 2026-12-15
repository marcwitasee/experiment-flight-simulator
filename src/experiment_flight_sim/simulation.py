"""Simulation engine entry point.

STUB — Day 1 of the build plan. Returns fake but contract-shaped rows so the
Streamlit UI and agent layer can be built before the real engine lands. The
stats lead replaces the body of ``run_simulation`` on Day 2 without changing
the signature or the returned columns (see ``docs/interface-contract.md``).

The fake numbers are deterministic for a given seed and move in the directions
the real engine should: spillover pulls the user-level estimate toward zero,
peeking inflates the false-positive rate, and so on.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

DESIGNS: tuple[str, ...] = ("user_level", "switchback", "geo", "cuped")
FAILURES: tuple[str, ...] = ("none", "spillover", "srm", "peeking", "novelty", "carryover")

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
    "runtime_s",
)

# Plausible power by design for the +3% default effect (fake, stub only).
_BASE_POWER = {"user_level": 0.86, "switchback": 0.62, "geo": 0.41, "cuped": 0.94}
# Fraction of the true effect a design recovers when nothing goes wrong.
_BASE_RECOVERY = {"user_level": 1.0, "switchback": 0.98, "geo": 0.96, "cuped": 1.0}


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
    bias_pct = (mean_estimate - true_effect) / true_effect * 100.0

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
        "runtime_s": round(float(n_runs * rng.uniform(0.002, 0.008)), 2),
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
        ``carryover``. Missing keys fall back to the spec defaults.
    designs:
        Any of ``user_level``, ``switchback``, ``geo``, ``cuped``.
    failures:
        Any of ``none``, ``spillover``, ``srm``, ``peeking``, ``novelty``,
        ``carryover``.
    n_runs:
        Monte Carlo runs per cell.
    seed:
        Seed for reproducible fake results.

    Returns
    -------
    pandas.DataFrame
        Columns: ``design``, ``failure``, ``n_runs``, ``true_effect``,
        ``mean_estimate``, ``bias_pct``, ``false_positive_rate``, ``power``,
        ``ci_coverage``, ``runtime_s``.
    """
    _validate_inputs(spec, designs, failures, n_runs)

    rows = [
        _cell_row(design, failure, spec, n_runs, seed, design_index, failure_index)
        for design_index, design in enumerate(designs)
        for failure_index, failure in enumerate(failures)
    ]
    return pd.DataFrame(rows, columns=list(RESULT_COLUMNS))
