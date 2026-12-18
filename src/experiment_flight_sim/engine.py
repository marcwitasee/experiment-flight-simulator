"""Monte Carlo core: runs one (design, failure) cell many times.

Pipeline per run:
    generate_data -> design.assign -> apply_effect -> failure.apply
    -> draw_outcomes -> design.estimate (at each look)
"""

from __future__ import annotations

from types import ModuleType

import numpy as np
import pandas as pd

from experiment_flight_sim.data import apply_effect, draw_outcomes, generate_data


def data_layout(
    design: ModuleType, failure: ModuleType | None, spec: dict, looks: list[int]
) -> tuple[str, list[int]]:
    """Coarsest data the design and failure still need.

    Grain is "unit" if either module needs one row per unit, else "cluster".
    Time bins split at every boundary the design asks for and after every look.
    """
    modules = [m for m in (design, failure) if m is not None]
    grains = {getattr(m, "GRAIN", "unit") for m in modules}
    grain = "unit" if "unit" in grains else "cluster"
    edges = {day + 1 for day in looks}
    for m in modules:
        if hasattr(m, "time_edges"):
            edges.update(m.time_edges(spec))
    return grain, sorted(edges)


def _data_at_looks(data: pd.DataFrame, looks: list[int], collapse: bool):
    """Yield the data available at each look day.

    With ``collapse``, each unit (or cluster) becomes one row holding its
    cumulative outcome up to the look: same estimate, far fewer rows.
    """
    day = data["day"].to_numpy()
    if not collapse:
        for look in looks:
            yield data[day <= look]
        return

    unit = data["unit_id"].to_numpy()
    key = unit if (unit >= 0).all() else data["cluster_id"].to_numpy()
    n_keys = int(key.max()) + 1
    starts = np.flatnonzero(np.bincount(day))
    n_bins = len(starts)
    b = np.searchsorted(starts, day)
    cum = np.bincount(
        key * n_bins + b, weights=data["outcome"].to_numpy(), minlength=n_keys * n_bins
    ).reshape(n_keys, n_bins).cumsum(axis=1)

    present = np.bincount(key, minlength=n_keys) > 0
    static = {}
    static_cols = ["unit_id", "cluster_id", "n_units", "treated"]
    if "pre_outcome" in data.columns:
        # Pre-period covariate (CUPED): constant within a unit, kept per unit.
        static_cols.append("pre_outcome")
    for col in static_cols:
        arr = np.zeros(n_keys, dtype=data[col].dtype)
        arr[key] = data[col].to_numpy()
        static[col] = arr[present]
    cum = cum[present]
    view = pd.DataFrame({**static, "day": 0, "n_days": 0, "outcome": cum[:, 0]})
    for look in looks:
        last_bin = int(np.searchsorted(starts, look, side="right")) - 1
        # One frame reused across looks; only the cumulative columns change.
        view["n_days"] = look + 1
        view["outcome"] = cum[:, last_bin]
        yield view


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
    grain, edges = data_layout(design, failure, spec, looks)
    # Designs with no time detail can be fed one cumulative row per unit/cluster.
    collapse = not (hasattr(design, "time_edges") and design.time_edges(spec))

    effects = np.empty(n_runs)
    covered = np.empty(n_runs, dtype=bool)
    significant = np.empty(n_runs, dtype=bool)
    for i in range(n_runs):
        data = generate_data(spec, rng, grain, edges)
        data["treated"] = design.assign(data, spec, rng)
        data = apply_effect(data, true_effect)
        if failure is not None:
            data = failure.apply(data, spec, rng)
        data = draw_outcomes(data, rng)

        sig = False
        for view in _data_at_looks(data, looks, collapse):
            result = design.estimate(view, alpha)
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
    # Spread of the per-run estimates (finite values only): the Monte Carlo
    # noise behind the mean estimate, so a low-power design's bias_pct can be
    # judged against its own noise instead of a fixed 5%.
    finite_effects = alt["effects"][np.isfinite(alt["effects"])]
    sd_estimate = (
        float(np.std(finite_effects, ddof=1)) if len(finite_effects) > 1 else float("nan")
    )
    return {
        "n_runs": n_runs,
        "true_effect": true_effect,
        "mean_estimate": mean_estimate,
        "bias_pct": bias_pct,
        "false_positive_rate": float(null["significant"].mean()),
        "power": float(alt["significant"].mean()),
        "ci_coverage": float(alt["covered"].mean()),
        "sd_estimate": sd_estimate,
    }
