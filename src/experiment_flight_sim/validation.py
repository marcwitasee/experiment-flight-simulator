"""Validation tests that can be called on any design or failure plug-in.

Used by the test suite and by the red team agent to accept or reject
AI-written modules automatically.
"""

from __future__ import annotations

from types import ModuleType

import numpy as np

from experiment_flight_sim.data import apply_effect, generate_data
from experiment_flight_sim.engine import cell_metrics

# Smaller than the app default so validation runs in CI in reasonable time.
VALIDATION_SPEC: dict = {
    "n_users": 5_000,
    "n_regions": 20,
    "days": 28,
    # Per unit per day (equivalent to the 0.8/week default).
    "baseline": 0.8 / 7.0,
    "true_effect": 0.03,
    "split": 0.5,
}

REQUIRED_COLUMNS = ("unit_id", "cluster_id", "day", "treated")

MAX_ABS_BIAS_PCT = 5.0
COVERAGE_RANGE = (0.93, 0.97)
# 500 null runs give a Monte Carlo SE of about 1 point on a 5% rate, so the
# band is 5% ± 2 SE. A 4–6% band would fail a correct design ~30% of the time.
FPR_RANGE = (0.03, 0.07)


def pass_limits(
    n_runs: int,
    sd_estimate: float | None = None,
    true_effect: float | None = None,
) -> dict[str, float]:
    """Pass limits for a cell with ``n_runs`` Monte Carlo runs.

    The hard-coded bands above assume 500 runs. At other run counts the
    binomial noise on a 5% rate changes, so these limits widen or shrink to
    5% / 95% ± 2 standard errors: ~0.069 / 0.931 at 500 runs, ~0.081 / 0.919
    at 200.

    The bias limit is 5% of the true effect, plus 3 Monte Carlo standard
    errors of the mean estimate when ``sd_estimate`` (spread of the per-run
    estimates) and ``true_effect`` are both given and finite:
    ``5 + 300 * sd_estimate / (sqrt(n_runs) * |true_effect|)``. A low-power
    design (e.g. geo with 20 regions) has a large sd, so its noisy bias is not
    flagged as a break; without the inputs the limit stays at 5%. Bias gets 3
    standard errors rather than the 2 used for rates because many cells are
    checked per run, and 2 SE still let noise through as false alarms.
    """
    if n_runs <= 0:
        raise ValueError("n_runs must be positive")
    half_width = 2.0 * float(np.sqrt(0.05 * 0.95 / n_runs))
    bias_max = MAX_ABS_BIAS_PCT
    if sd_estimate is not None and true_effect is not None:
        sd = float(sd_estimate)
        effect = float(true_effect)
        if np.isfinite(sd) and np.isfinite(effect) and effect != 0:
            bias_max = MAX_ABS_BIAS_PCT + 300.0 * sd / (np.sqrt(n_runs) * abs(effect))
    return {
        "fpr_max": 0.05 + half_width,
        "coverage_min": 0.95 - half_width,
        "bias_max_pct": float(bias_max),
    }


def validate_design(
    design: ModuleType, spec: dict | None = None, n_runs: int = 500, seed: int = 42
) -> dict:
    """No failure: bias < 5%, CI coverage 93–97%, null false-positive rate 3–7%."""
    spec = {**VALIDATION_SPEC, **(spec or {})}
    m = cell_metrics(design, None, spec, n_runs, np.random.default_rng(seed))
    checks = {
        "bias": abs(m["bias_pct"]) < MAX_ABS_BIAS_PCT,
        "coverage": COVERAGE_RANGE[0] <= m["ci_coverage"] <= COVERAGE_RANGE[1],
        "false_positive_rate": FPR_RANGE[0] <= m["false_positive_rate"] <= FPR_RANGE[1],
    }
    return {"passed": all(checks.values()), "checks": checks, **m}


def validate_failure(
    failure: ModuleType,
    design: ModuleType,
    spec: dict | None = None,
    seed: int = 42,
) -> dict:
    """Runs, keeps the required columns, and changes nothing at intensity 0.

    A failure module must define ``INTENSITY_KEY``: the spec key that sets how
    strong the failure is (0 = switched off).
    """
    spec = {**VALIDATION_SPEC, **(spec or {})}
    rng = np.random.default_rng(seed)
    data = generate_data(spec, rng)
    data["treated"] = design.assign(data, spec, rng)
    data = apply_effect(data, float(spec["true_effect"]))

    checks: dict[str, bool] = {}
    error = None
    try:
        key = failure.INTENSITY_KEY
        out = failure.apply(data.copy(), spec, rng)
        checks["keeps_columns"] = all(c in out.columns for c in (*REQUIRED_COLUMNS, "rate"))
        off = failure.apply(data.copy(), {**spec, key: 0.0}, rng)
        checks["no_op_at_zero"] = off.shape == data.shape and np.allclose(
            off["rate"].to_numpy(), data["rate"].to_numpy()
        )
        checks["runs"] = True
    except Exception as exc:  # any crash means the module is rejected
        checks["runs"] = False
        error = repr(exc)
    return {"passed": bool(checks) and all(checks.values()), "checks": checks, "error": error}
