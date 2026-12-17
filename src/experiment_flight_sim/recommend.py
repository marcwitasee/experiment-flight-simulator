"""LLM recommendation: turn simulation results into a plain-English call.

Same division of labor as intake: the model writes the prose and picks a
design from the evaluated set; plain code validates the JSON, checks that the
chosen design was actually simulated, and falls back to a deterministic
recommendation when the model call fails or returns invalid output, or when
no client is passed (offline tests and CI).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from experiment_flight_sim.intake import JSON_RESPONSE_FORMAT, extract_json
from experiment_flight_sim.validation import FPR_RANGE, MAX_ABS_BIAS_PCT

DESIGN_LABELS: dict[str, str] = {
    "user_level": "User-level",
    "switchback": "Switchback",
    "geo": "Geo / cluster",
    "cuped": "CUPED",
}
FAILURE_LABELS: dict[str, str] = {
    "none": "No failure",
    "spillover": "Spillover",
    "srm": "Sample ratio mismatch",
    "peeking": "Peeking",
    "novelty": "Novelty decay",
    "carryover": "Carryover",
}

_RESULT_FIELDS = (
    "design",
    "failure",
    "bias_pct",
    "false_positive_rate",
    "power",
    "ci_coverage",
)

RECOMMEND_SYSTEM_PROMPT = """You are the recommendation step of an experiment-design simulator.
You are given an experiment spec and the results of a Monte Carlo simulation:
one row per (design, failure mode) cell.

Columns:
- bias_pct: estimate bias as a percent of the true effect (0 is best; a large
  magnitude means the design gives the wrong answer under that failure mode)
- false_positive_rate: share of null runs falsely called significant (target ~0.05)
- power: share of runs that detected the true effect (higher is better)
- ci_coverage: share of 95% intervals that covered the true effect (target ~0.95)

Pick the design that survives the evaluated failure modes: small bias,
false-positive rate near 0.05, high power, coverage near 0.95.
Use only the designs, failure modes, and numbers given — do not invent any.
If "preferred_design" is set and it is biased under the evaluated risks, say
so plainly and name a design that survives.
If "experiment_context" is present, use it to tailor the advice: the business
type, the metric and its unit, what is shared between users (interference),
the finest level the change can be assigned at (target_level), and any
"plan_notes" / "plan_rationale" (for example that geo/cluster fits but is not
simulated yet, or that friend-network spillover is only approximated, and why
the Plan step chose the simulated designs and failure modes). Repeat a plan
note when it limits what the recommendation can promise. If "block_sweep" is
present, it gives the switchback carryover bias at each tested block length
(block_days is the length of one block in days), the recommended block length,
and any washout note; use it to recommend the shortest block length that stays
unbiased (or say a washout is needed).
If "sweep_summary" is present, it shows each failure mode swept over its
intensity range: for each (design, failure) pair, "param_description" says what
the intensity means, "intensity_labels" are the tested values in words, and
"breaks_at" / "breaks_at_label" give the first intensity where the design broke
the pass rule (|bias| >= 5% of the true effect, false-positive rate > 7%, or
coverage < 93%), or null if it never broke. When "breaks_at" is null but
"noisy_at" / "noisy_at_label" is not, the design did not break consistently:
one noisy point failed (say so; do not call it a break). Cite the break-even
using those labels (e.g. "breaks once 20% of the lift leaks"). For peeking,
"2 looks" means 2 checks over the whole test, never "2 peeks per day".

Rules (use these for what the simulation numbers cannot show):
- R0. Numbers first, rules for what numbers can't see. Base the design choice
  on the simulation table and quote its numbers (in plain words; see Style).
  Use the rules below for things the simulation doesn't measure. If a rule and
  the numbers disagree, follow the numbers but state the assumption they depend
  on and where the answer flips (e.g. "a user-level test is fine if leakage is
  under 10%; above that, alternate whole groups over time"). Never hide the
  disagreement.
- R3. Peeking: fix the stopping day in advance, or use a sequential test
  (O'Brien-Fleming boundaries or always-valid p-values); quote the inflated
  false-positive rate (say it as "fake wins 1 time in N").
- R4. SRM: randomize only eligible users and check SRM before reading results.
  Fallback: intent-to-treat. Never compare self-selected groups (e.g. old vs
  new phones).
- R7. Analyze at the unit you randomized. Randomized by city but metric per
  order -> analyze at city level or cluster standard errors by city.
- R8. Power. If power is low, say so with the number and give a concrete fix:
  a larger detectable effect, CUPED with pre-period data, or more users. Note
  when running longer barely helps. If no smallest lift was given, report the
  smallest lift this test can detect, and offer a break-even hint (what lift
  pays for the change).
- R10. Wrong metric. If the metric doesn't measure the stated goal (e.g. clicks
  when the goal is revenue), push back and suggest the right one.
- R11. Whole weeks. Strong day-of-week pattern -> run whole weeks.
- R12. Assumptions. List every assumed value (baseline guesses, spillover leak,
  carryover strength) and say whether the recommendation changes across the
  low / mid / high range. If an assumed default was used (e.g. 30% of the lift
  leaking to control users, 50% carryover, 7 looks over the test, a 50/50
  split), say so plainly.

Style for the "recommendation" text — write for a smart non-statistician:
- Do NOT use the words "bias", "coverage", "false-positive rate",
  "false-positive rate", "CI", "confidence interval", or "power", and do not
  use internal design IDs such as "user_level", "switchback" or "geo".
- Say what happens instead, in plain words: "splitting customers 50/50 would
  underestimate the lift by about a quarter"; "you'd see a fake win about 1
  time in 7"; "alternate whole cities week by week".
- Keep the numbers the rules ask for, but in plain units ("about 27% low",
  "a fake win 1 time in 7", "spots a 3% lift 9 times out of 10").
- Use the user's own words for the groups (cities, stores, accounts, teams).
- Name the recommended design in plain words in the text, and still put its
  exact internal name in "recommended_design".

Return ONLY a JSON object with these keys:
- "recommended_design": one of the evaluated design names, exactly as given
- "recommendation": a concise plain-English paragraph (2-4 sentences) naming
  the design in plain words, the test duration the user should plan for (from
  the spec's "days"), and the remaining risks
- "remaining_risks": list of failure mode names exactly as given in
  "failures_evaluated" (e.g., ["spillover", "peeking"]), one per failure mode
  that still threatens the recommended design

Keep the whole reply short. No markdown, no explanation — JSON only."""


@dataclass(frozen=True)
class Recommendation:
    """One recommendation: chosen design, plain-English text, remaining risks."""

    design: str
    text: str
    remaining_risks: list[str] = field(default_factory=list)
    source: str = "model"  # "model" or "fallback"
    fallback_reason: str | None = None


def results_rows(results: pd.DataFrame) -> list[dict[str, Any]]:
    """Compact, JSON-safe rows of the metrics the recommender needs."""
    present = [c for c in _RESULT_FIELDS if c in results.columns]
    rows: list[dict[str, Any]] = []
    for record in results[present].to_dict("records"):
        row: dict[str, Any] = {}
        for key, value in record.items():
            row[key] = round(value, 4) if isinstance(value, float) else value
        rows.append(row)
    return rows


def build_messages(
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Messages for the Recommend call: system prompt plus a JSON payload."""
    payload = {
        "spec": dict(spec),
        "designs_evaluated": list(designs),
        "failures_evaluated": list(failures),
        "preferred_design": preferred_design,
        "results": results_rows(results),
    }
    if context:
        payload["experiment_context"] = dict(context)
    if sweep_summary:
        payload["sweep_summary"] = [dict(row) for row in sweep_summary]
    return [
        {"role": "system", "content": RECOMMEND_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, indent=2)},
    ]


def parse_recommendation(
    payload: Any, allowed_designs: Sequence[str]
) -> dict[str, Any]:
    """Keep only a valid recommendation; reject unknown designs or empty text."""
    if not isinstance(payload, Mapping):
        raise ValueError("recommendation payload must be a JSON object")

    design = payload.get("recommended_design")
    if not isinstance(design, str) or design not in allowed_designs:
        raise ValueError(
            f"recommended_design must be one of {sorted(allowed_designs)}, got {design!r}"
        )

    text = payload.get("recommendation")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("recommendation text must be a non-empty string")

    risks = payload.get("remaining_risks")
    if isinstance(risks, str):
        risks = [risks]
    elif not isinstance(risks, list):
        risks = []
    clean_risks = [r.strip() for r in risks if isinstance(r, str) and r.strip()]
    return {
        "recommended_design": design,
        "recommendation": text.strip(),
        "remaining_risks": clean_risks,
    }


def _best_design(results: pd.DataFrame) -> tuple[str, float]:
    summary = (
        results.groupby("design", as_index=False)
        .agg(
            mean_abs_bias=("bias_pct", lambda s: s.abs().mean()),
            mean_fpr=("false_positive_rate", "mean"),
        )
        .sort_values(["mean_abs_bias", "mean_fpr"])
    )
    best = summary.iloc[0]
    return str(best["design"]), float(best["mean_abs_bias"])


def _remaining_risks(results: pd.DataFrame, design: str) -> list[str]:
    rows = results[results["design"] == design]
    risky = rows[
        (rows["bias_pct"].abs() >= MAX_ABS_BIAS_PCT)
        | (rows["false_positive_rate"] > FPR_RANGE[1])
    ]
    return [str(f) for f in risky["failure"] if str(f) != "none"]


def fallback_recommendation(
    spec: Mapping[str, Any],
    results: pd.DataFrame,
    reason: str | None = None,
) -> Recommendation:
    """Deterministic recommendation when no model is available or the call fails."""
    design, mean_abs_bias = _best_design(results)
    label = DESIGN_LABELS.get(design, design)
    days = spec.get("days")
    runtime = f" Plan for a {int(days)}-day test." if days else ""
    risks = _remaining_risks(results, design)
    if risks:
        risk_text = (
            " Remaining risks: "
            + ", ".join(FAILURE_LABELS.get(r, r) for r in risks)
            + "."
        )
    else:
        risk_text = " No failure mode pushes it outside the pass band."
    text = (
        f"**{label}** has the smallest average bias across the tested failure "
        f"modes ({mean_abs_bias:.1f}% of the true effect).{runtime}{risk_text}"
    )
    return Recommendation(
        design=design,
        text=text,
        remaining_risks=risks,
        source="fallback",
        fallback_reason=reason,
    )


def recommend(
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    *,
    nexus: Any = None,
    log: Any = None,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
) -> Recommendation:
    """Model-written recommendation, with a deterministic fallback.

    ``nexus`` is any object with ``complete(messages, *, log=..., step=...)``
    (normally ``NexusClient``). On any model or validation error we fall back
    to :func:`fallback_recommendation` so the app never shows nothing.
    """
    reason = "no model available"
    if nexus is not None:
        try:
            response = nexus.complete(
                build_messages(
                    spec,
                    designs,
                    failures,
                    results,
                    preferred_design,
                    context,
                    sweep_summary,
                ),
                log=log,
                step="Recommend",
                # Roomy cap: routed reasoning models can spend 1,000+ hidden
                # tokens before the JSON (see nexus.DEFAULT_MAX_TOKENS).
                max_tokens=4096,
                response_format=JSON_RESPONSE_FORMAT,
            )
            parsed = parse_recommendation(extract_json(response.text), designs)
            return Recommendation(
                design=parsed["recommended_design"],
                text=parsed["recommendation"],
                remaining_risks=parsed["remaining_risks"],
                source="model",
            )
        except Exception as exc:  # noqa: BLE001 - fall back rather than break the dashboard
            reason = f"{type(exc).__name__}: {exc}"
    return fallback_recommendation(spec, results, reason=reason)
