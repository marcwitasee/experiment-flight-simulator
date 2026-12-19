"""LLM recommendation: turn simulation results into a plain-English call.

Same division of labor as intake: the model writes the prose and picks a
design from the evaluated set; plain code validates the JSON, checks that the
chosen design was actually simulated, and falls back to a deterministic
recommendation when the model call fails or returns invalid output, or when
no client is passed (offline tests and CI).
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from experiment_flight_sim.intake import JSON_RESPONSE_FORMAT, extract_json
from experiment_flight_sim.labels import design_title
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
The srm row never decides the design: sample ratio mismatch breaks every
design the same way, and its fix is process — randomize only eligible users
and check the split before reading results (R4). CUPED is a power booster
only: recommend it solely when the user has pre-period data on the same users
(experiment_context.pre_period_data is true) AND its no-failure row catches
the effect more often than every other evaluated design. Never recommend
CUPED because its srm row looks less bad: the pre-period adjustment only
hides part of the damage from treated users who never got the change, so it
does not fix SRM.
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
- "title": short plain headline for the recommendation card (at most 10 words),
  naming the design in the user's own words and the concrete plan, e.g.
  "Take turns by city, switching every 7 days" or "Split people 50/50 for the
  full 28 days". The app adds a check mark and the small print itself.
- "why": ONE sentence saying why, with the key number from the crash test in
  plain words, wrapping that number in **double asterisks** so the card shows
  it in bold, e.g. "Riders in the same city compete for the same drivers, so
  splitting people 50/50 would show only **about 70% of the real effect**,
  while taking turns by city keeps the answer close."
- "do": list of 2 to 3 short instructions (imperatives of at most 15 words,
  without the word "Do:"), e.g. "fix the end date (day 28) in advance and
  don't stop early".
- "check": one short line (no "Check before trusting results:" prefix) tailored
  to the case: an app change -> "old app versions can't get the change"; an
  email change -> "spam filters don't block the emails"; a split of regions ->
  "the split of cities is close to 50/50".
- "remaining_risks": list of failure mode names exactly as given in
  "failures_evaluated" (e.g., ["spillover", "peeking"]), one per failure mode
  that still threatens the recommended design

The card shows title, why, a catch-rate sentence the app adds itself, the "do"
bullets and the "check" line. None of title, why, do or check may contain the
words "bias", "coverage", "false-positive", "FPR", "p-value", "confidence
interval", "power" or internal design IDs such as "user_level" or "geo" outside
parentheses. Plain words first; you may put the formal term in parentheses
right after, the first time it appears (e.g. "underestimates the lift (bias)",
"customers affect each other (spillover)").

Keep the whole reply short. No markdown, no explanation — JSON only."""


REVIEW_SYSTEM_PROMPT = """You are the second-opinion reviewer of an experiment-design simulator.
Another model has written the recommendation card in "recommendation_card".
Check that card against the rules R0-R12 and the card format R13 below, using
only the designs, failure modes and numbers given in this message (spec,
designs_evaluated, failures_evaluated, preferred_design, results, and any
experiment_context, block_sweep or sweep_summary — same fields as the Recommend
step; results has one row per design and failure mode with bias_pct,
false_positive_rate, power and ci_coverage).

You may change WORDING only. The design choice comes from the simulation
numbers, not from you: keep "recommended_design" exactly as the card has it.
If you believe a different design is right, say so in "issues" and leave the
card's design unchanged.

Rules:
- R0. Numbers first, rules for what the numbers can't see. Base the design
  choice on the simulation table and quote its numbers in plain words. If a
  rule and the numbers disagree, follow the numbers but state the assumption
  and where the answer flips. Never hide the disagreement.
- R1. Interference: recommend switchback or geo, even if the user asked for
  user_level; one sentence on why, with the number.
- R2. Carryover: recommend the shortest block length the sweep shows as
  unbiased (often ~7 days), or geo.
- R3. Peeking: fix the stopping day in advance or use a sequential test;
  quote the inflated false-win rate as "fake wins 1 time in N".
- R4. SRM: randomize only eligible users and check SRM before reading results;
  fallback intent-to-treat; never compare self-selected groups.
- R5. Don't over-engineer easy cases: no shared resource, no interference ->
  user_level.
- R6. Randomize at the level where users interact: accounts, cities,
  restaurants -> geo with that cluster.
- R7. Analyze at the unit you randomized.
- R8. Power: if low, say so with the number and give a concrete fix (a larger
  detectable effect, CUPED with pre-period data, or more users). Note when
  running longer barely helps. If no smallest lift was given, report the
  smallest lift the test can detect.
- R9. CUPED as a power booster when pre-period data on the same users exists;
  it doesn't fix interference or srm — its srm row never justifies a design.
- R10. Wrong metric: push back and suggest the right one.
- R11. Whole weeks when there is a strong day-of-week pattern.
- R12. Assumptions: list every assumed value and say whether the
  recommendation changes across the low / mid / high range.
- R13. Card format: "title" at most 10 words naming the recommended design in
  the user's own words and the concrete plan; "why" ONE sentence with the key
  number in plain words wrapped in **double asterisks**; "do" at most 3 short
  imperative bullets (at most 15 words each, no "Do:" prefix); "check" one
  short line on what to check before trusting results (no prefix);
  "remaining_risks" failure-mode names exactly as given in
  failures_evaluated; body (title + why + do + check) under ~80 words.
- Style: write for a smart non-statistician. Never use the words "bias",
  "coverage", "false-positive", "FPR", "p-value", "confidence interval",
  "power" or internal design IDs such as "user_level", "geo", "cuped" outside
  parentheses in the card or in the issues; a formal term may appear in
  parentheses right after the plain words (e.g. "underestimates the lift
  (bias)"). Use the user's own words for the groups. Do not invent numbers,
  designs or failure modes.

Reply with ONLY a JSON object with these keys:
- "verdict": "pass" when the card follows the rules and needs no change;
  "revise" when a rule is broken or a required number or fix is missing.
- "issues": list of short plain-language strings, one per problem found
  ([] when the verdict is "pass").
- "revised": when the verdict is "revise", the corrected card as an object
  with the Recommend keys (recommended_design, title, why, do, check,
  remaining_risks) that would pass the rules; null when the verdict is
  "pass". If the verdict is "pass", set "revised" to null.

Keep the whole reply short. No markdown, no explanation — JSON only."""


# Words the recommendation card must never show (docs/plain-language.md §6).
_JARGON = re.compile(
    r"\b(bias|biased|fpr|coverage|p-value|pvalue|p\s+value|false[- ]positive[s]?|"
    r"confidence interval|user_level|geo|cuped|power)\b",
    re.IGNORECASE,
)
# Text inside parentheses is allowed: a formal term may follow the plain words
# the first time it appears, e.g. "underestimates the lift (bias)".
_PARENTHESIS = re.compile(r"\([^)]*\)")


def _outside_parentheses(text: str) -> str:
    """Text with parenthesised asides removed, for the jargon check."""
    return _PARENTHESIS.sub("", text)


@dataclass(frozen=True)
class Recommendation:
    """One recommendation, structured for the card (docs/plain-language.md §6).

    ``title`` names the design in plain words, ``why`` is one sentence with the
    key number, ``do`` holds 2-3 short instructions and ``check`` is the
    "Check before trusting results" line. The catch-rate sentence is added by
    the page from the crash test, not by the model. ``remaining_risks`` keeps
    the internal failure names for the red team / logs.
    """

    design: str
    title: str
    why: str
    do: list[str] = field(default_factory=list)
    check: str = ""
    remaining_risks: list[str] = field(default_factory=list)
    source: str = "model"  # "model" or "fallback"
    fallback_reason: str | None = None

    @property
    def text(self) -> str:
        """Plain paragraph form (why + do + check) for logs and fallbacks."""
        parts = [f"{self.title}. {self.why}"]
        parts.extend(f"Do: {item}" for item in self.do)
        if self.check:
            parts.append(f"Check before trusting results: {self.check}")
        return " ".join(parts)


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


def _recommend_payload(
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The JSON payload shared by Recommend and the second-opinion reviewer."""
    payload: dict[str, Any] = {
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
    return payload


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
    payload = _recommend_payload(
        spec, designs, failures, results, preferred_design, context, sweep_summary
    )
    return [
        {"role": "system", "content": RECOMMEND_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, indent=2)},
    ]


def build_review_messages(
    recommendation: Recommendation,
    spec: Mapping[str, Any],
    designs: Sequence[str],
    failures: Sequence[str],
    results: pd.DataFrame,
    preferred_design: str | None = None,
    context: Mapping[str, Any] | None = None,
    sweep_summary: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Messages for the Review call: the Recommend payload plus the card to check."""
    payload = _recommend_payload(
        spec, designs, failures, results, preferred_design, context, sweep_summary
    )
    payload["recommendation_card"] = {
        "recommended_design": recommendation.design,
        "title": recommendation.title,
        "why": recommendation.why,
        "do": list(recommendation.do),
        "check": recommendation.check,
        "remaining_risks": list(recommendation.remaining_risks),
    }
    return [
        {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, indent=2)},
    ]


def _clean_text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def parse_recommendation(
    payload: Any, allowed_designs: Sequence[str]
) -> dict[str, Any]:
    """Keep only a valid, jargon-free recommendation; reject anything else."""
    if not isinstance(payload, Mapping):
        raise ValueError("recommendation payload must be a JSON object")

    design = payload.get("recommended_design")
    if not isinstance(design, str) or design not in allowed_designs:
        raise ValueError(
            f"recommended_design must be one of {sorted(allowed_designs)}, got {design!r}"
        )

    title = _clean_text(payload, "title")
    why = _clean_text(payload, "why")
    check = _clean_text(payload, "check")

    do = payload.get("do")
    if isinstance(do, str):
        do = [do]
    if not isinstance(do, list):
        raise ValueError("do must be a list of 1-3 short instructions")
    clean_do = [
        item.strip().removeprefix("Do:").strip()
        for item in do
        if isinstance(item, str) and item.strip()
    ][:3]
    if not clean_do:
        raise ValueError("do must contain at least one instruction")

    for field_name, text in [
        ("title", title),
        ("why", why),
        ("check", check),
        *[("do", item) for item in clean_do],
    ]:
        match = _JARGON.search(_outside_parentheses(text))
        if match:
            raise ValueError(f"{field_name} uses jargon {match.group(0)!r}: {text!r}")

    risks = payload.get("remaining_risks")
    if isinstance(risks, str):
        risks = [risks]
    elif not isinstance(risks, list):
        risks = []
    clean_risks = [r.strip() for r in risks if isinstance(r, str) and r.strip()]
    return {
        "recommended_design": design,
        "title": title,
        "why": why,
        "do": clean_do,
        "check": check,
        "remaining_risks": clean_risks,
    }


def cuped_power_eligible(results: pd.DataFrame, *, pre_period_data: Any) -> bool:
    """True when CUPED may be recommended on power grounds alone.

    CUPED uses pre-period data on the same users to cut person-to-person
    noise; that is all it does. In the simulator the pre-period covariate also
    partly corrects for treated users who silently drop out, so CUPED's
    ``srm`` row looks about half as bad as user-level's while the problem
    stays just as broken (S11: 163% vs 85% bias at 20% of treated users lost).
    CUPED is therefore eligible only when the user has pre-period data AND it
    catches the effect more often than every other evaluated design on the
    no-failure row. Its ``srm`` row is never grounds for choosing it.
    """
    if pre_period_data is not True:
        return False
    if results is None or getattr(results, "empty", True):
        return False
    if not {"design", "failure", "power"} <= set(results.columns):
        return False
    none_rows = results[results["failure"] == "none"]
    powers = {
        str(row["design"]): float(row["power"])
        for _, row in none_rows.iterrows()
        if pd.notna(row["power"])
    }
    cuped_power = powers.get("cuped")
    if cuped_power is None or not math.isfinite(cuped_power):
        return False
    others = [p for design, p in powers.items() if design != "cuped"]
    if not others:
        # Only CUPED was evaluated: nothing to compare, so its srm row cannot
        # have driven the choice.
        return True
    return cuped_power > max(others)


def _best_design(
    results: pd.DataFrame, pre_period_data: Any = None
) -> tuple[str, float]:
    """Rank the designs by mean |bias| then FPR — never on the srm row.

    SRM breaks every design the same way (it is a guardrail, not a crash-test
    cell), and crediting CUPED's smaller srm damage is exactly the artifact
    that must not pick a design (see :func:`cuped_power_eligible`), so srm
    rows are dropped from the ranking for every design. CUPED itself is
    excluded unless it is power-eligible.
    """
    ranked = results
    if {"design", "failure"} <= set(results.columns):
        ranked = ranked[ranked["failure"] != "srm"]
        if not cuped_power_eligible(ranked, pre_period_data=pre_period_data):
            without_cuped = ranked[ranked["design"] != "cuped"]
            if not without_cuped.empty:
                ranked = without_cuped
    summary = (
        ranked.groupby("design", as_index=False)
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


_RISK_FIXES: dict[str, str] = {
    "peeking": "fix the end date in advance and don't stop early",
    "spillover": "alternate whole groups over time instead of splitting people",
    "carryover": "use longer turns and skip the first day of each turn",
    "srm": "randomize only people who can get the change, then check the split",
}


def fallback_recommendation(
    spec: Mapping[str, Any],
    results: pd.DataFrame,
    reason: str | None = None,
    context: Mapping[str, Any] | None = None,
) -> Recommendation:
    """Deterministic, plain-language recommendation when the model is unusable."""
    design, mean_abs_bias = _best_design(
        results, pre_period_data=(context or {}).get("pre_period_data")
    )
    group_label = str((context or {}).get("group_label") or "")
    title = design_title(design, group_label)
    days = spec.get("days")
    runtime = f" for the full {int(days)} days" if days else ""
    why = (
        f"{title}{runtime} stays closest to the real effect across the problems "
        f"we tested: on average it lands within about {mean_abs_bias:.0f}% of the "
        "true effect."
    )
    risks = _remaining_risks(results, design)
    do = [_RISK_FIXES[r] for r in risks if r in _RISK_FIXES][:2]
    if not do:
        do = [f"run the test for the full {int(days)} days and don't stop early"]
    check = (
        "the split of groups is close to 50/50 before reading results"
        if design != "user_level"
        else "both groups are the same size before reading results"
    )
    return Recommendation(
        design=design,
        title=title,
        why=why,
        do=do,
        check=check,
        remaining_risks=risks,
        source="fallback",
        fallback_reason=reason,
    )


# Roomy cap for Recommend and Review: routed reasoning models can spend
# thousands of hidden tokens before the JSON. Seen live: Review cut off at
# 4,096 completion tokens returned no JSON at all.
AGENT_MAX_TOKENS = 8192


def _was_cut_off(response: Any, max_tokens: int) -> bool:
    """True when the reply stopped at the token cap (reasoning models)."""
    if getattr(response, "finish_reason", None) == "length":
        return True
    completion = getattr(response, "completion_tokens", None)
    return completion is not None and completion >= max_tokens


def _complete_json(
    nexus: Any,
    messages: list[dict[str, str]],
    *,
    log: Any,
    step: str,
    max_tokens: int = AGENT_MAX_TOKENS,
) -> Any:
    """One JSON-mode call, retried once with double the cap if cut off."""
    kwargs: dict[str, Any] = {
        "log": log,
        "step": step,
        "response_format": JSON_RESPONSE_FORMAT,
    }
    response = nexus.complete(messages, max_tokens=max_tokens, **kwargs)
    if _was_cut_off(response, max_tokens):
        response = nexus.complete(messages, max_tokens=max_tokens * 2, **kwargs)
    return response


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
            response = _complete_json(
                nexus,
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
            )
            parsed = parse_recommendation(extract_json(response.text), designs)
            if parsed["recommended_design"] == "cuped" and not cuped_power_eligible(
                results, pre_period_data=(context or {}).get("pre_period_data")
            ):
                # CUPED is a power booster, not an SRM fix: in the simulator its
                # pre-period covariate partly corrects for dropped treated
                # users, which makes its srm row look better without fixing
                # anything. Reject the choice; the fallback picks on the
                # non-srm rows only.
                raise ValueError(
                    "cuped was recommended without power grounds: no pre-period "
                    "data on the same users, or it does not catch the effect "
                    "more often than the other designs (its srm row never "
                    "justifies it)"
                )
            return Recommendation(
                design=parsed["recommended_design"],
                title=parsed["title"],
                why=parsed["why"],
                do=parsed["do"],
                check=parsed["check"],
                remaining_risks=parsed["remaining_risks"],
                source="model",
            )
        except Exception as exc:  # noqa: BLE001 - fall back rather than break the dashboard
            reason = f"{type(exc).__name__}: {exc}"
    return fallback_recommendation(spec, results, reason=reason, context=context)


# ------------------------------------------------- second-opinion reviewer
@dataclass(frozen=True)
class ReviewResult:
    """Outcome of the second-opinion check on a recommendation card.

    ``verdict`` is the reviewer's call ("pass", "revise") or "unavailable"
    when the review call failed. ``recommendation`` is always the card to show:
    the revised card when it was adopted, otherwise the original. ``source``
    says which happened: "passed" (original kept, reviewer approved),
    "revised" (revised card adopted), "kept" (reviewer asked for changes but
    the rewrite was missing, failed our checks, or proposed a different
    design — the reviewer may change wording only) or "unavailable" (model or
    parse error; ``reason`` says why).

    ``disagreement`` is set only when the reviewer proposed a different design
    than the simulation-based recommendation: a short visible note
    ("Second opinion disagrees: <reason>") while the original design is kept.
    """

    verdict: str
    issues: list[str] = field(default_factory=list)
    recommendation: Recommendation | None = None
    source: str = "unavailable"
    reason: str | None = None
    disagreement: str | None = None


def parse_review(payload: Any, allowed_designs: Sequence[str]) -> dict[str, Any]:
    """Validate a reviewer reply.

    An invalid or missing ``revised`` card is reported in ``revised_error``
    rather than raised: the review itself succeeded, we just keep the original
    card. Issues are capped at 3, shortened and dropped if they use jargon
    outside parentheses, since the page shows them in plain language.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("review payload must be a JSON object")
    verdict = payload.get("verdict")
    if verdict not in ("pass", "revise"):
        raise ValueError(f"verdict must be 'pass' or 'revise', got {verdict!r}")

    raw_issues = payload.get("issues")
    if isinstance(raw_issues, str):
        raw_issues = [raw_issues]
    elif not isinstance(raw_issues, list):
        raw_issues = []
    issues: list[str] = []
    for item in raw_issues:
        if not isinstance(item, str) or not item.strip():
            continue
        text = " ".join(item.split())
        if len(text) > 200:
            text = text[:197].rstrip() + "..."
        if _JARGON.search(_outside_parentheses(text)):
            continue
        issues.append(text)
        if len(issues) >= 3:
            break

    revised: dict[str, Any] | None = None
    revised_error: str | None = None
    if verdict == "revise":
        raw_revised = payload.get("revised")
        if raw_revised is None:
            revised_error = "no revised card returned"
        else:
            try:
                revised = parse_recommendation(raw_revised, allowed_designs)
            except ValueError as exc:
                revised_error = str(exc)

    return {
        "verdict": verdict,
        "issues": issues,
        "revised": revised,
        "revised_error": revised_error,
    }


def review_recommendation(
    recommendation: Recommendation,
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
) -> ReviewResult:
    """Second-opinion check of a recommendation card against rules R0-R13.

    Makes ONE Nexus Auto call logged as step "Review". The reviewer may change
    wording only: a revised card is adopted only when the verdict is "revise",
    it passes the same validation and plain-language checks as Recommend, AND
    it keeps the original design. A revision that proposes a different design
    is not adopted; the original card stays and ``disagreement`` carries a
    visible "Second opinion disagrees: <reason>" note. Any model or parse
    error returns an "unavailable" result that keeps the original card, so the
    reviewer never crashes or blocks the results page.
    """
    if nexus is None:
        return ReviewResult(
            verdict="unavailable",
            recommendation=recommendation,
            source="unavailable",
            reason="no model available",
        )
    try:
        response = _complete_json(
            nexus,
            build_review_messages(
                recommendation,
                spec,
                designs,
                failures,
                results,
                preferred_design,
                context,
                sweep_summary,
            ),
            log=log,
            step="Review",
        )
        parsed = parse_review(extract_json(response.text), designs)
    except Exception as exc:  # noqa: BLE001 - never break the results page
        return ReviewResult(
            verdict="unavailable",
            recommendation=recommendation,
            source="unavailable",
            reason=f"{type(exc).__name__}: {exc}",
        )

    if parsed["verdict"] == "pass":
        return ReviewResult(
            verdict="pass",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="passed",
        )
    if parsed["revised"] is None:
        return ReviewResult(
            verdict="revise",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="kept",
            reason=parsed["revised_error"],
        )

    revised = parsed["revised"]
    if revised["recommended_design"] != recommendation.design:
        # The reviewer may change wording only: the design choice comes from
        # the simulation numbers, not from a second model. Keep the original
        # card entirely (the rewrite was written around the other design) and
        # surface the disagreement as a visible note.
        reason = (
            parsed["issues"][0]
            if parsed["issues"]
            else (
                "it suggests "
                f"{design_title(str(revised['recommended_design']))} instead"
            )
        )
        return ReviewResult(
            verdict="revise",
            issues=parsed["issues"],
            recommendation=recommendation,
            source="kept",
            reason="reviewer proposed a different design; "
            "only wording changes are allowed",
            disagreement=f"Second opinion disagrees: {reason}",
        )
    risks = revised["remaining_risks"]
    if not risks and revised["recommended_design"] == recommendation.design:
        risks = list(recommendation.remaining_risks)
    adopted = Recommendation(
        design=revised["recommended_design"],
        title=revised["title"],
        why=revised["why"],
        do=revised["do"],
        check=revised["check"],
        remaining_risks=risks,
        source="model",
    )
    return ReviewResult(
        verdict="revise",
        issues=parsed["issues"],
        recommendation=adopted,
        source="revised",
    )
