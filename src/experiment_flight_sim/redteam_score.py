"""PLACEHOLDER attack-damage scoring — owned by the stats lead.

The red team loop needs two things from this module:

- ``passes(metrics)`` — whether a design survives an attack. This placeholder
  reuses the validation pass rule already used by ``sweeps.break_reasons``:
  |bias| >= 5% of the true effect, false-positive rate > 7%, or coverage < 93%.
- ``damage_score(metrics)`` — a single number used to rank attacks, higher is
  more damaging. This placeholder is the worst excess over the pass band
  (e.g. 30% bias -> 30 / 5 - 1 = 5.0), clipped at 0 inside the band.

The stats lead owns the validation gate and attack-damage scoring. Replace
the bodies of ``passes`` and ``damage_score`` (keep the signatures); the red
team report stores the raw per-(attack, design) metrics, so re-ranking with a
new score does not need to re-run models or the simulation engine. Both
functions accept a mapping with the contract metric keys (``bias_pct``,
``false_positive_rate``/``false_positive_rate``, ``ci_coverage``); missing or
NaN metrics count as no evidence of damage.

The red team accepts any ``score_fn(metrics) -> float``, so tests and callers
can pass a different score without editing this file.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from experiment_flight_sim.validation import (
    COVERAGE_RANGE,
    FPR_RANGE,
    MAX_ABS_BIAS_PCT,
)

PLACEHOLDER = True


def _finite(value: object) -> float | None:
    """Float value, or None when missing, non-numeric, or NaN/inf."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def break_reasons(metrics: Mapping[str, object]) -> list[str]:
    """Why an attack breaks a design, using the validation pass rule."""
    reasons: list[str] = []
    bias = _finite(metrics.get("bias_pct"))
    fpr = _finite(metrics.get("false_positive_rate"))
    coverage = _finite(metrics.get("ci_coverage"))
    if bias is not None and abs(bias) >= MAX_ABS_BIAS_PCT:
        reasons.append("bias")
    if fpr is not None and fpr > FPR_RANGE[1]:
        reasons.append("false positives")
    if coverage is not None and coverage < COVERAGE_RANGE[0]:
        reasons.append("coverage")
    return reasons


def passes(metrics: Mapping[str, object]) -> bool:
    """True when the attack leaves the design inside the pass band."""
    return not break_reasons(metrics)


def damage_score(metrics: Mapping[str, object]) -> float:
    """PLACEHOLDER ranking score: worst excess over the pass band, >= 0."""
    bias = _finite(metrics.get("bias_pct"))
    fpr = _finite(metrics.get("false_positive_rate"))
    coverage = _finite(metrics.get("ci_coverage"))

    ratios: list[float] = []
    if bias is not None:
        ratios.append(abs(bias) / MAX_ABS_BIAS_PCT)
    if fpr is not None:
        ratios.append(fpr / FPR_RANGE[1])
    if coverage is not None and coverage > 0:
        ratios.append(COVERAGE_RANGE[0] / coverage)
    if not ratios:
        return 0.0
    return round(max(0.0, max(ratios) - 1.0), 4)
