"""Monte Carlo core: runs one (design, failure) cell many times.

Pipeline per run:
    generate_data -> design.assign -> apply_effect -> failure.apply
    -> draw_outcomes -> design.estimate (at each look)
"""

from __future__ import annotations

from types import ModuleType

import numpy as np

from experiment_flight_sim.data import apply_effect, draw_outcomes, generate_data


def simulate_runs(
    design: ModuleType,
    failure: ModuleType | None,
    spec: dict,
    true_effect: float,
    n_runs: int,
    rng: np.random.Generator,
    alpha: float = 0.05,
) -> dict:
    """Arrays over runs: effect estimate, CI covers truth, declared significant."""
    days = int(spec["days"])
    looks = failure.looks(spec) if failure is not None and hasattr(failure, "looks") else None
    looks = sorted(set(looks or [days - 1]))

    effects = np.empty(n_runs)
    covered = np.empty(n_runs, dtype=bool)
    significant = np.empty(n_runs, dtype=bool)
    for i in range(n_runs):
        data = generate_data(spec, rng)
        data["treated"] = design.assign(data, spec, rng)
        data = apply_effect(data, true_effect)
        if failure is not None:
            data = failure.apply(data, spec, rng)
        data = draw_outcomes(data, rng)

        sig = False
        for day in looks:
            result = design.estimate(data[data["day"] <= day], alpha)
            sig = sig or result["p_value"] < alpha
        # `result` is now the estimate at the last look.
        effects[i] = result["effect"]
        covered[i] = result["ci_low"] <= true_effect <= result["ci_high"]
        significant[i] = sig
    return {"effects": effects, "covered": covered, "significant": significant}


def cell_metrics(
    design: ModuleType,
    failure: ModuleType | None,
    spec: dict,
    n_runs: int,
    rng: np.random.Generator,
) -> dict:
    """Contract metrics for one cell: effect runs plus null (zero-effect) runs."""
    true_effect = float(spec["true_effect"])
    alt = simulate_runs(design, failure, spec, true_effect, n_runs, rng)
    null = simulate_runs(design, failure, spec, 0.0, n_runs, rng)
    mean_estimate = float(alt["effects"].mean())
    bias_pct = (mean_estimate - true_effect) / true_effect * 100.0 if true_effect else 0.0
    return {
        "n_runs": n_runs,
        "true_effect": true_effect,
        "mean_estimate": mean_estimate,
        "bias_pct": bias_pct,
        "false_positive_rate": float(null["significant"].mean()),
        "power": float(alt["significant"].mean()),
        "ci_coverage": float(alt["covered"].mean()),
    }
