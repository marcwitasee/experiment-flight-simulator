"""Attack-damage scoring for the red team (owned by the stats lead).

An AI-written attack is scored per (attack, design) row against the same
design's no-failure baseline (the grid's ``none`` row):

- Pass/fail uses ``validation.pass_limits(n_runs, sd_estimate, true_effect)``,
  the same noise-aware rule the sweeps use, read from the row itself.
- The verdict compares the attack's excess over those limits with the
  baseline's excess (incremental rule): where the baseline is inside a limit,
  any excess over it breaks the design; where the baseline is already over a
  limit, the attack breaks it only by adding at least one more full limit of
  excess (relative excess >= 1). Otherwise the design *held*. A row that
  cannot be scored (error note, missing/NaN metric, an implausible
  |bias| > 300%, or a spread at floating-point zero — the attack wiped out
  the signal) is *couldn't score*. A *held* verdict becomes *too noisy to
  tell* when the design's no-failure power is below summary.POWER_FLOOR.
- ``damage`` is the largest excess over the limits as a multiple of the limit
  (e.g. 30% bias with a 5% limit -> (30 - 5) / 5 = 5.0), relative to the
  baseline. It is used only for ranking: broke first (highest damage first),
  then held, then couldn't score last.

``passes(metrics)`` and ``damage_score(metrics)`` keep their one-argument
forms; the row carries ``n_runs``, ``sd_estimate`` and ``true_effect``. The
red team accepts any ``score_fn(metrics) -> float`` to override the damage
number for ranking.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping

from experiment_flight_sim.summary import POWER_FLOOR
from experiment_flight_sim.validation import pass_limits

# A |bias| above this is not a believable measurement of the design; the
# attack's code almost certainly broke the data.
MAX_PLAUSIBLE_BIAS_PCT = 300.0
# Validation band when a row does not carry its own run count.
DEFAULT_N_RUNS = 500
# A spread at or below this fraction of the effect scale is floating-point
# zero: every run produced the same estimate, so the attack wiped out the
# signal (issue #9). This is a numerical tolerance, not a tuned threshold.
DEGENERATE_SD_TOL = 1e-9

BROKE = "broke"
HELD = "held"
COULDN_T_SCORE = "couldn't score"
TOO_NOISY = "too noisy to tell"

_REASON_MISSING = "couldn't measure the result"
_REASON_IMPLAUSIBLE = "result not believable (bias over 300%), check the attack's code"
_REASON_DEGENERATE = "the attack wiped out the signal, check the attack"
_REASON_TOO_NOISY = "this design can't detect your effect, so passing means little"

_ERROR_NOTE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", re.DOTALL)
_ERROR_HINTS = {
    "TimeoutError": "took too long",
    "RecursionError": "hit infinite recursion",
}
# User-facing text for an attack/result that ran out of memory. Never show the
# raw "MemoryError: ..." (or the interpreter's allocation message) to users.
MEMORY_ERROR_MESSAGE = "Couldn't run: the demo server ran out of memory"
_MEMORY_ERROR = re.compile(r"\bMemoryError\b")


def is_memory_error(value: object) -> bool:
    """True when a sandbox note or error message reports a MemoryError."""
    return bool(_MEMORY_ERROR.search(str(value or "")))


def friendly_note(value: object) -> str:
    """Display text for a sandbox note/error: no raw MemoryError to users."""
    text = "" if value is None else str(value)
    return MEMORY_ERROR_MESSAGE if is_memory_error(text) else text
# Design refusal messages start with the design's own name (see designs/).
_DESIGN_REFUSAL_PREFIXES = ("geo needs", "switchback needs")


def _finite(value: object) -> float | None:
    """Float value, or None when missing, non-numeric, or NaN/inf."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _note_text(row: Mapping[str, object] | None) -> str:
    if row is None:
        return ""
    note = row.get("note")
    if note is None:
        return ""
    text = str(note).strip()
    return "" if text.lower() in ("", "nan", "none") else text


def _split_error(note: str) -> tuple[str, str]:
    """(ErrorType, message) from a sandbox note like 'MemoryError: ...'."""
    match = _ERROR_NOTE.match(note)
    if match and (match.group(1).endswith(("Error", "Exception"))):
        return match.group(1), match.group(2).strip()
    return "error", note


def _limits(metrics: Mapping[str, object]) -> dict[str, float]:
    n_runs = _finite(metrics.get("n_runs"))
    if n_runs is None or n_runs <= 0:
        n_runs = DEFAULT_N_RUNS
    return pass_limits(
        int(n_runs),
        sd_estimate=_finite(metrics.get("sd_estimate")),
        true_effect=_finite(metrics.get("true_effect")),
    )


def _excess(metrics: Mapping[str, object], limits: Mapping[str, float]) -> dict[str, float]:
    """Excess over each pass limit as a multiple of the limit (0 inside)."""
    bias = _finite(metrics.get("bias_pct"))
    fpr = _finite(metrics.get("false_positive_rate"))
    coverage = _finite(metrics.get("ci_coverage"))
    out = {"bias": 0.0, "false positives": 0.0, "coverage": 0.0}
    if bias is not None:
        out["bias"] = max(
            0.0, (abs(bias) - limits["bias_max_pct"]) / limits["bias_max_pct"]
        )
    if fpr is not None:
        out["false positives"] = max(0.0, (fpr - limits["fpr_max"]) / limits["fpr_max"])
    if coverage is not None and coverage > 0:
        out["coverage"] = max(
            0.0, (limits["coverage_min"] - coverage) / limits["coverage_min"]
        )
    return out


def break_reasons(metrics: Mapping[str, object]) -> list[str]:
    """Formal reasons the row is outside the pass limits (noise-aware)."""
    excess = _excess(metrics, _limits(metrics))
    return [name for name, value in excess.items() if value > 0]


def passes(metrics: Mapping[str, object]) -> bool:
    """True only when the verdict is ``held`` (not broke, couldn't score, or
    too noisy to tell)."""
    return score_row(metrics)["verdict"] == HELD


def _degenerate_spread(metrics: Mapping[str, object]) -> bool:
    """True when the runs produced no real variation in the estimate (#9).

    Defined by the spread (``sd_estimate``), never by a bias value: a spread
    at or below ``DEGENERATE_SD_TOL`` times the effect scale is floating-point
    zero (e.g. an attack that erases the treatment in both arms leaves the
    same ~0 estimate in every run). A missing/NaN spread is not judged here.
    """
    sd = _finite(metrics.get("sd_estimate"))
    if sd is None:
        return False
    effect = _finite(metrics.get("true_effect"))
    scale = max(1.0, abs(effect)) if effect is not None else 1.0
    return sd <= DEGENERATE_SD_TOL * scale


def _below_power_floor(baseline: Mapping[str, object] | None) -> bool:
    """True when the design's no-failure power is under summary.POWER_FLOOR.

    Reuses the crash test's own "too small to detect" floor (#26) instead of
    a new threshold; a missing power or baseline is not judged here.
    """
    if baseline is None:
        return False
    power = _finite(baseline.get("power"))
    return power is not None and power < POWER_FLOOR


def _unscorable_reason(
    metrics: Mapping[str, object], baseline: Mapping[str, object] | None
) -> str | None:
    note = _note_text(metrics)
    if note:
        error_type, message = _split_error(note)
        baseline_note = _note_text(baseline)
        if baseline_note:
            # The design itself cannot run this spec: the baseline row failed
            # with the same refusal, so the attack never got to run.
            _, baseline_message = _split_error(baseline_note)
            if message == baseline_message or (
                baseline_message and baseline_message in message
            ):
                return f"this design can't run here: {baseline_message}"
        elif message.lower().startswith(_DESIGN_REFUSAL_PREFIXES):
            return f"this design can't run here: {message}"
        if error_type == "MemoryError" or is_memory_error(note):
            return MEMORY_ERROR_MESSAGE
        hint = _ERROR_HINTS.get(error_type)
        detail = f"{error_type}, e.g. {hint}" if hint else error_type
        return f"couldn't run ({detail})"
    for key in ("bias_pct", "false_positive_rate", "ci_coverage"):
        if _finite(metrics.get(key)) is None:
            return _REASON_MISSING
    bias = _finite(metrics.get("bias_pct"))
    if bias is not None and abs(bias) > MAX_PLAUSIBLE_BIAS_PCT:
        return _REASON_IMPLAUSIBLE
    if _degenerate_spread(metrics):
        return _REASON_DEGENERATE
    return None


def _reason_text(
    metrics: Mapping[str, object],
    reasons: list[str],
    baseline: Mapping[str, object] | None = None,
    existing: list[str] | None = None,
) -> str:
    """Plain-language reason for each broken metric.

    Metrics in ``existing`` were already over their limit with no attack; their
    wording compares the attack's value with the no-failure baseline.
    """
    existing = existing or []
    parts: list[str] = []
    bias = _finite(metrics.get("bias_pct"))
    fpr = _finite(metrics.get("false_positive_rate"))
    coverage = _finite(metrics.get("ci_coverage"))
    base_bias = _finite(baseline.get("bias_pct")) if baseline is not None else None
    base_fpr = (
        _finite(baseline.get("false_positive_rate")) if baseline is not None else None
    )
    base_coverage = _finite(baseline.get("ci_coverage")) if baseline is not None else None
    if "bias" in reasons and bias is not None:
        direction = "underestimates" if bias < 0 else "overestimates"
        if "bias" in existing and base_bias is not None:
            parts.append(
                "makes an existing problem worse: "
                f"{direction} the lift by about {abs(bias):.0f}% vs "
                f"{abs(base_bias):.0f}% with no attack (bias)"
            )
        else:
            parts.append(f"{direction} the lift by about {abs(bias):.0f}% (bias)")
    if "false positives" in reasons and fpr is not None:
        if "false positives" in existing and base_fpr is not None:
            parts.append(
                "makes an existing problem worse: shows wins that aren't real: "
                f"calls a win ~{fpr * 100:.0f}% of the time vs "
                f"~{base_fpr * 100:.0f}% with no attack (false positives)"
            )
        else:
            parts.append(
                "shows wins that aren't real: calls a win "
                f"~{fpr * 100:.0f}% of the time when there's no effect (false positives)"
            )
    if "coverage" in reasons and coverage is not None:
        if "coverage" in existing and base_coverage is not None:
            parts.append(
                "makes an existing problem worse: its 95% range misses the true "
                f"effect too often — holds only ~{coverage * 100:.0f}% of the time "
                f"vs ~{base_coverage * 100:.0f}% with no attack (coverage)"
            )
        else:
            parts.append(
                "its 95% range misses the true effect too often — holds only "
                f"~{coverage * 100:.0f}% of the time (coverage)"
            )
    return "; ".join(parts)


def score_row(
    metrics: Mapping[str, object],
    baseline: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Verdict, plain-language reason and ranking damage for one attack row.

    ``baseline`` is the same design's no-failure row (the grid's ``none`` row).
    When it is missing, the row is scored against the absolute pass limits.

    Incremental rule: a metric the baseline is already over (baseline excess
    > 0) only counts as broken when the attack adds at least one more full
    limit of excess (relative excess >= 1); otherwise the design held on that
    metric. A metric the baseline is inside keeps the plain rule: any excess
    over the limit breaks it.
    """
    unscorable = _unscorable_reason(metrics, baseline)
    if unscorable is not None:
        return {
            "verdict": COULDN_T_SCORE,
            "reason": unscorable,
            "damage": float("nan"),
            "passes": False,
            "reasons": [],
        }
    limits = _limits(metrics)
    attack_excess = _excess(metrics, limits)
    baseline_excess = (
        _excess(baseline, _limits(baseline)) if baseline is not None else {}
    )
    counted: dict[str, float] = {}
    existing: list[str] = []
    for name, value in attack_excess.items():
        base = baseline_excess.get(name, 0.0)
        relative = max(0.0, value - base)
        if base > 0:
            if relative >= 1.0:
                counted[name] = relative
                existing.append(name)
        elif relative > 0:
            counted[name] = relative
    reasons = list(counted)
    if reasons:
        return {
            "verdict": BROKE,
            "reason": _reason_text(metrics, reasons, baseline, existing),
            "damage": round(max(counted.values()), 4),
            "passes": False,
            "reasons": reasons,
        }
    if _below_power_floor(baseline):
        # #26: passing means little when the design could not detect the
        # user's effect even with no attack. "Broke" stays broke above.
        return {
            "verdict": TOO_NOISY,
            "reason": _REASON_TOO_NOISY,
            "damage": 0.0,
            "passes": False,
            "reasons": [],
        }
    return {
        "verdict": HELD,
        "reason": "held up",
        "damage": 0.0,
        "passes": True,
        "reasons": [],
    }


def damage_score(
    metrics: Mapping[str, object],
    baseline: Mapping[str, object] | None = None,
) -> float:
    """Ranking score: worst excess over the pass limits, as a multiple of the
    limit, relative to the baseline. 0.0 when held, NaN when unscorable."""
    return float(score_row(metrics, baseline)["damage"])
