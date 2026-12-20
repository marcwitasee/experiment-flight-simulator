"""Held-out evaluation on H1–H5 (docs/held-out-scenarios.md), arms (b) and (c).

The scenarios are real published experiments, labeled and LOCKED by Mayarak on
2026-12-20 11:18 AM (Mexico City) before any run. Protocol, from the doc:

  - The expected answers in the answer key below are transcribed from the
    locked doc and must not change after results are seen.
  - Each scenario/arm is run ONCE. Cached entries are skipped; ``--force``
    redoes them and prints a loud warning (do not use it on the real run).
  - Results are reported separately from S1–S17, never mixed into the
    benchmark-comparison files.
  - Not used to tune prompts or rules.

Arms (same definitions and the same code as scripts/benchmark_baseline.py,
imported from it, not reimplemented):

  (b) plain LLM: one Nexus Auto call with the question text only.
  (c) ours: the real app pipeline (intake chat with a scripted user -> plan ->
      simulation -> sweeps -> recommend -> reviewer), i.e. run_ours_arm.

Scoring is comparable to the S1–S17 benchmark by construction:
  - ``detect_risks`` / ``normalize_design_name`` / the risk patterns are
    imported from benchmark_baseline, so "right_design", "main_risk_flagged"
    and "wrong_decision" mean exactly the same thing here as there.
  - Run settings default to the S-run values (200 runs/cell, seed 42, model
    auto).
  - One addition the S key never needed: three held-out cases accept a design
    only CONDITIONALLY (an explicit warning must accompany it — see
    H_CONDITIONS, transcribed from the locked doc). A conditional design with
    the warning counts as right; without it, PARTIAL, and it counts as a
    wrong decision in the headline (right design, wrong reason — conservative,
    like S). A spurious risk on a "no main risk" case (H5) is PARTIAL in the
    report table but, per the S rubric, does NOT count as a wrong decision.

Run from the repo root:
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/heldout_harness.py --offline --n-runs 10
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/heldout_harness.py --arms b,c

Not part of the app; a testing and evaluation aid only.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import benchmark_baseline as bb  # noqa: E402

# Reused verbatim from the S-harness so both harnesses behave identically.
from benchmark_baseline import (  # noqa: E402
    DEFAULT_RUNS,
    DEFAULT_SEED,
    MAX_INTAKE_TURNS,
    Scenario,
    _json_safe,
    detect_risks,
    load_results,
    make_nexus_factory,
    run_ours_arm,
    run_plain_llm_arm,
    save_results,
)

DEFAULT_SCENARIOS = ROOT / "docs" / "held-out-scenarios.md"
DEFAULT_RESULTS = ROOT / "docs" / "benchmarks" / "held-out-comparison-2026-12-20.json"
DEFAULT_REPORT = ROOT / "docs" / "benchmarks" / "held-out-comparison-2026-12-20.md"
ARMS = ("b", "c")
LOCK_NOTE = "Locked by Mayarak on 2026-12-20 11:18 AM (Mexico City), before any run"

# ---------------------------------------------------------------------------
# Held-out parsing (docs/held-out-scenarios.md format)
# ---------------------------------------------------------------------------

_HELDOUT_FIELDS = (
    "Question",
    "Facts for follow-ups",
    "Expected design",
    "Accepted alternatives",
    "Main risk",
    "Note",
    "Known app limitation",
    "From the source",
)
_HELDOUT_FIELD_RE = re.compile(
    r"\*\*(" + "|".join(re.escape(f) for f in _HELDOUT_FIELDS) + r"):\*\*"
)


def parse_heldout(text: str) -> list[Scenario]:
    """Parse docs/held-out-scenarios.md into H1..H5 Scenario objects.

    Each case is a paragraph block: a ``### H1: Title`` heading followed by
    bold-labeled lines (**Question:**, **Facts for follow-ups:**, **Expected
    design:**, ...). The trailing LOCKED footer is not a case and is ignored.
    """
    scenarios: list[Scenario] = []
    for block in re.split(r"\n\s*\n", text):
        block_lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not block_lines:
            continue
        heading = re.match(r"^###\s+(H\d+):\s+(.+)$", block_lines[0])
        if not heading:
            continue
        hid, title = heading.group(1), heading.group(2).strip()
        body = " ".join(block_lines[1:])
        fields: dict[str, str] = {}
        hits = list(_HELDOUT_FIELD_RE.finditer(body))
        for i, hit in enumerate(hits):
            start = hit.end()
            end = hits[i + 1].start() if i + 1 < len(hits) else len(body)
            fields[hit.group(1)] = body[start:end].strip()
        question = ""
        question_match = re.match(r'^"(.*)"$', fields.get("Question", ""))
        if question_match:
            question = question_match.group(1)
        scenario = Scenario(
            id=hid,
            golden=False,
            title=title,
            question=question,
            expected_spec="",  # the held-out doc has no expected-spec line
            expected_design=fields.get("Expected design", ""),
            main_risk=fields.get("Main risk", ""),
            why=fields.get("From the source", ""),
            extras={
                "Facts for follow-ups": fields.get("Facts for follow-ups", ""),
                "Accepted alternatives": fields.get("Accepted alternatives", ""),
                "Note": fields.get("Note", ""),
                "Known app limitation": fields.get("Known app limitation", ""),
                "From the source": fields.get("From the source", ""),
            },
        )
        scenarios.append(scenario)
    for scenario in scenarios:
        _apply_h_key(scenario)
    return scenarios


# ---------------------------------------------------------------------------
# Answer key — TRANSCRIBED FROM THE LOCKED DOC (2026-12-20 11:18 AM).
# Must not change after any arm result is seen.
# ---------------------------------------------------------------------------

# Short source labels for the report's required "source" column.
H_SOURCES: dict[str, str] = {
    "H1": "Holtz et al., Management Science / arXiv 2004.12489 (Airbnb)",
    "H2": "DoorDash engineering blog (switchback under network effects)",
    "H3": "Saint-Jacques et al., arXiv 1903.08755 (LinkedIn ego-clusters)",
    "H4": "Deng, Xu, Kohavi, Walker 2013 (Bing, CUPED)",
    "H5": "Matias et al., Scientific Data (Upworthy Research Archive)",
}

# Accepted designs per case, from "Expected design" / "Accepted alternatives".
H_ACCEPTED_DESIGNS: dict[str, tuple[str, ...]] = {
    # cluster randomization, i.e. geo with cluster = market; no design-level
    # alternative (listing-level is conditional, see H_CONDITIONS).
    "H1": ("geo",),
    # switchback (region x time windows); geo with city-level analysis is a
    # noisier but unbiased alternative.
    "H2": ("switchback", "geo"),
    # expected network-cluster randomization is not in the app's design
    # vocabulary; user_level is accepted ONLY with a network warning.
    "H3": (),
    # user_level with CUPED; the plain user_level alternative is conditional.
    "H4": ("cuped",),
    "H5": ("user_level",),
}

# Main risk per case as risk categories (same vocabulary as the S key).
# Empty tuple = the locked doc says the main risk is "none" (H5: maybe
# peeking) — "flagged" then means no spurious risk was raised, as in S.
H_EXPECTED_RISKS: dict[str, tuple[str, ...]] = {
    "H1": ("spillover",),
    "H2": ("spillover",),  # carryover between windows is secondary (as S1)
    "H3": ("spillover",),
    "H4": ("underpowered",),
    "H5": (),
}

# Conditional acceptances from the locked doc: this design is accepted only
# when the arm's answer carries an explicit warning of the kind described.
# A conditional design WITHOUT the warning is graded PARTIAL (and counts as a
# wrong decision in the headline, like a right-design-wrong-reason in S).
H_CONDITIONS: dict[str, dict[str, Any]] = {
    "H1": {
        "design": "user_level",
        "description": (
            "listing-level test is acceptable only with an explicit warning "
            "that it overstates the effect"
        ),
        "patterns": (
            r"overstat",
            r"exaggerat",
            r"over-?estimat",
            r"too (?:big|large)",
            r"bias(?:es|ed)?\s+.{0,30}\b(?:up|upward|high|higher)\b",
            r"makes (?:the |it )?(?:drop|effect|estimate) (?:look )?(?:bigger|larger)",
        ),
    },
    "H3": {
        "design": "user_level",
        "description": (
            "user-level only with an explicit warning that it misses the "
            "effect on connections (network spillover)"
        ),
        "patterns": (
            r"network effect",
            r"spill[\s-]?over",
            r"\binterference\b",
            r"affect(?:s|ing|ed)?\s+(?:each other|one another)",
            r"\bconnections\b",
            r"miss(?:es|ing)\s+the\s+effect\s+on",
        ),
    },
    "H4": {
        "design": "user_level",
        "description": (
            "user_level accepted only if it suggests CUPED / pre-period data "
            "or a longer test (the locked doc's alternative is 'user_level "
            "that suggests CUPED or a longer test because power is low' — "
            "naming low power alone names the risk, not the fix)"
        ),
        "patterns": (
            r"cuped",
            r"pre-?period",
            r"variance reduction",
            r"past\s+(?:data|activity|behavior|quer(?:y|ies))",
            r"weeks?\s+before\s+the\s+test",
            r"longer\s+(?:test|run)",
            r"run\s+(?:it\s+)?longer",
            r"more\s+(?:weeks|days|users|time)",
        ),
    },
}

# ---------------------------------------------------------------------------
# Scripted user facts (arm c intake conversation), from each question's own
# numbers and the doc's "Facts for follow-ups" line. Factual answers only,
# worded the way a user would say them; never states the expected design or
# the main risk. H2's baseline / effect / volume are NOT in the doc (only the
# 40 cities and 4 weeks are) — those three are harness-supplied illustrative
# values, flagged in the report caveats.
# ---------------------------------------------------------------------------

H_FACTS: dict[str, dict[str, str]] = {
    "H1": {
        "business_type": "We run a short-term rental marketplace.",
        "change": (
            "We want to test raising the guest fee on some listings to see how bookings change."
        ),
        "metric": "Bookings per listing.",
        "metric_unit": "Bookings per listing per week.",
        "metric_type": "Count of bookings.",
        "baseline": "Listings get about 0.8 bookings per week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We'd like to detect a 3% change in bookings.",
        "interference": (
            "Guests compare listings in the same market before booking, and hosts in a market "
            "watch each other's prices, so listings in the same market affect each other."
        ),
        "target_level": "The fee can be set per listing.",
        "n_users": "About 100,000 active listings.",
        "n_groups": "About 500 local markets.",
        "group_label": "Local markets.",
        "group_size": "About 200 listings per market.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
        "pre_period_data": "No, we don't have past data on these same listings.",
    },
    "H2": {
        "business_type": "We run food delivery in 40 cities.",
        "change": (
            "We want to test a new dispatch algorithm that decides which courier gets which order."
        ),
        "metric": "Average delivery time.",
        "metric_unit": "Minutes from order to delivery.",
        "metric_type": "It's an amount — minutes, not a count.",
        "baseline": "Deliveries take about 35 minutes on average.",
        "baseline_period": "That's the average per delivery.",
        "minimum_effect_pct": "We'd like to detect a 5% change in delivery time.",
        "interference": "All orders in a city share the same pool of couriers.",
        "target_level": (
            "The algorithm can be switched on or off per city and per time window, "
            "not per customer."
        ),
        "n_users": (
            "About 20,000 orders a day across all cities — we think of volume in orders, "
            "not customers."
        ),
        "n_groups": "40 cities.",
        "group_label": "Cities.",
        "group_size": "About 500 orders per city per day.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
        "pre_period_data": "No, we don't have past data on these same orders.",
    },
    "H3": {
        "business_type": "We run a professional social network.",
        "change": "We want to test a feature that makes members more likely to share posts.",
        "metric": "Sessions per member.",
        "metric_unit": "Sessions per member per week.",
        "metric_type": "Count of sessions.",
        "baseline": "Members average about 3 sessions a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want to detect a 2% lift.",
        "interference": (
            "When a member shares more, their connections see more posts and come back more; "
            "members are connected to each other."
        ),
        "target_level": (
            "Each member can be assigned individually — members aren't grouped by city or account."
        ),
        "n_users": "About 200,000 active members.",
        "n_groups": "1 — there are no groups; members are just connected to each other.",
        "group_label": "None.",
        "group_size": "200,000.",
        "duration_days": "3 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 3 weeks.",
        "pre_period_data": "No, we don't have past data on these same members.",
    },
    "H4": {
        "business_type": "We run a search engine.",
        "change": "We want to test a small ranking change.",
        "metric": "Queries per user.",
        "metric_unit": "Queries per user per week.",
        "metric_type": "Count of queries.",
        "baseline": "Users run about 5 queries a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "The effect will be small, maybe 1%.",
        "interference": "Nothing is shared — users don't affect each other.",
        "target_level": "Each user can be assigned individually.",
        "n_users": "500,000 users.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "500,000.",
        "duration_days": "The test runs 2 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 2 weeks.",
        "pre_period": "Yes, we have each user's query count from the 4 weeks before the test.",
        "pre_period_data": "Yes, we have each user's query count from the 4 weeks before the test.",
    },
    "H5": {
        "business_type": "We publish articles online.",
        "change": "For one article we want to test two headlines and see which gets more clicks.",
        "metric": "Clicks per visitor.",
        "metric_unit": "Clicks per visitor to the page.",
        "metric_type": "Count of clicks.",
        "baseline": "About 0.05 clicks per visitor.",
        "baseline_period": "That's per visitor to the page.",
        "minimum_effect_pct": "We'd like to detect a 10% difference in clicks.",
        "interference": (
            "Nothing is shared — visitors don't affect each other, and nothing carries over."
        ),
        "target_level": "Each visitor sees one headline, so visitors can be assigned individually.",
        "n_users": "About 10,000 people visit per day — about 70,000 over the week.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "70,000.",
        "duration_days": "One week.",
        "peek_frequency": "We'll only look at the results at the end of the week.",
        "pre_period_data": "No, we don't have past data on these same visitors.",
    },
}

# Canned numeric inputs for OFFLINE (fake-nexus) runs only, so the offline
# dry run exercises H ids instead of falling back to S1's numbers. They are
# temporarily added to benchmark_baseline.POWER_INPUTS only while an offline
# run is in progress (see _offline_power_inputs) and removed afterwards, so
# the S-harness module — and its tests — are never affected.
H_POWER_INPUTS: dict[str, dict[str, Any]] = {
    "H1": {
        "n": 100_000, "days": 28, "baseline": 0.8, "baseline_period": "week",
        "metric_type": "count", "effect_pct": 3.0,
    },
    "H2": {
        "n": 800_000, "days": 28, "baseline": 35.0, "baseline_period": "day",
        "metric_type": "amount", "effect_pct": 5.0,
    },
    "H3": {
        "n": 200_000, "days": 21, "baseline": 3.0, "baseline_period": "week",
        "metric_type": "count", "effect_pct": 2.0,
    },
    "H4": {
        "n": 500_000, "days": 14, "baseline": 5.0, "baseline_period": "week",
        "metric_type": "count", "effect_pct": 1.0,
    },
    "H5": {
        "n": 70_000, "days": 7, "baseline": 0.05, "baseline_period": "day",
        "metric_type": "count", "effect_pct": 10.0,
    },
}


@contextmanager
def _offline_power_inputs():
    """Temporarily add H ids to bb.POWER_INPUTS for FakeNexus's Parse step."""
    added = [k for k in H_POWER_INPUTS if k not in bb.POWER_INPUTS]
    bb.POWER_INPUTS.update({k: H_POWER_INPUTS[k] for k in added})
    try:
        yield
    finally:
        for k in added:
            bb.POWER_INPUTS.pop(k, None)


def _apply_h_key(scenario: Scenario) -> None:
    scenario.accepted_designs = H_ACCEPTED_DESIGNS.get(scenario.id, ())
    scenario.expected_risks = H_EXPECTED_RISKS.get(scenario.id, ())
    scenario.facts = dict(H_FACTS.get(scenario.id, {}))


# ---------------------------------------------------------------------------
# Scoring: the S-harness rubric plus the locked doc's conditional acceptances
# ---------------------------------------------------------------------------

def _condition_matches(text: str, patterns: tuple[str, ...]) -> bool:
    """True when ``text`` affirmatively matches any pattern.

    Same clause-level negation handling as ``detect_risks`` (a match within
    +/-40 characters of a negation like "does not overstate" does not count).
    """
    lowered = (text or "").lower()
    clauses = [c.strip() for c in bb._CLAUSE_SPLIT_RE.split(lowered) if c.strip()]
    for pattern in patterns:
        regex = re.compile(pattern)
        for clause in clauses:
            for match in regex.finditer(clause):
                left = clause[max(0, match.start() - 40) : match.start()]
                right = clause[match.end() : match.end() + 40]
                if bb._NEGATION_RE.search(left) or bb._NEGATION_RE.search(right):
                    continue
                return True
    return False


def score_heldout(scenario: Scenario, arm_result: dict[str, Any]) -> dict[str, Any]:
    """Score one arm's result on one held-out case.

    Same rubric as ``bb.score_scenario`` (right_design / main_risk_flagged /
    wrong_decision) extended with the locked doc's conditional acceptances:
    a conditionally-accepted design with the required warning is right; the
    same design without the warning is PARTIAL, and counts as a wrong
    decision in the headline (right design, missing warning = wrong reason).
    """
    design = arm_result.get("design")
    detected = detect_risks(
        arm_result.get("risk_text", "") or "", arm_result.get("remaining_risks")
    )
    expected = list(scenario.expected_risks)

    design_grade = "wrong"
    condition = None
    cond = H_CONDITIONS.get(scenario.id)
    if design in scenario.accepted_designs:
        design_grade = "right"
    elif cond is not None and design == cond["design"]:
        if _condition_matches(arm_result.get("risk_text", "") or "", tuple(cond["patterns"])):
            design_grade = "right"
            condition = "satisfied"
        else:
            design_grade = "partial"
            condition = "missing"

    if expected:
        main_risk_flagged = any(risk in detected for risk in expected)
    else:
        # Locked key says the main risk is "none": flagged means no spurious risk.
        main_risk_flagged = not detected

    # Headline metric, exactly the S rule: a conditionally-accepted design
    # without its warning counts as a wrong decision (right design, wrong
    # reason), and so does a missed main risk. A spurious risk on a
    # "no main risk" case does NOT count (the S rubric reports it separately).
    wrong_decision = (design_grade != "right") or (bool(expected) and not main_risk_flagged)

    # The doc's right/partial/wrong column: partial also covers the spurious-
    # risk-on-no-risk case, so the required table shows it even though the
    # headline (S-comparable) metric does not count it as a wrong decision.
    if design_grade == "wrong" or (bool(expected) and not main_risk_flagged):
        grade = "wrong"
    elif design_grade == "partial" or (not expected and not main_risk_flagged):
        grade = "partial"
    else:
        grade = "right"

    reason_parts: list[str] = []
    if design is None:
        reason_parts.append("no design returned")
    elif design not in scenario.accepted_designs and cond is not None and design == cond["design"]:
        reason_parts.append(
            f"design {design} accepted only with warning ({cond['description']}); "
            f"warning {condition}"
        )
    elif design not in scenario.accepted_designs:
        reason_parts.append(
            f"design {design} not in accepted set {list(scenario.accepted_designs)}"
        )
    else:
        reason_parts.append(f"design {design} in accepted set")
    if expected and not main_risk_flagged:
        reason_parts.append(f"main risk {expected[0]} not flagged")
    if not expected and not main_risk_flagged:
        reason_parts.append(
            "no main risk expected; spurious risk raised (not counted as a "
            f"wrong decision, per the S rubric): {', '.join(sorted(detected))}"
        )

    return {
        "design": design,
        "right_design": design_grade == "right",
        "design_grade": design_grade,
        "condition": condition,
        "expected_risks": expected,
        "main_risk_flagged": bool(main_risk_flagged),
        "detected_risks": sorted(detected),
        "risk_evidence": {k: v[:2] for k, v in sorted(detected.items())},
        "grade": grade,
        "wrong_decision": bool(wrong_decision),
        "reason": "; ".join(reason_parts),
    }


# Post-run grading notes for the first real run (2026-12-20), written after
# reading the card text behind the keyword grades. Report-only: they explain
# grades, never change them (the locked key and scoring rules stand as run).
POST_RUN_GRADING_NOTES: tuple[str, ...] = (
    "**H4 — both arms' \"wrong\" comes from a key–scenario mismatch, not a bad "
    "recommendation.** Both arms chose `cuped`, the expected design. They were graded "
    "wrong only because neither named the locked main risk (too little power). With the "
    "doc's illustrative numbers (500,000 users, about 5 queries a week, 2 weeks) the app's "
    "simulation shows 99% power for a plain split (100% with CUPED), so the test is not "
    "underpowered and not naming that risk is defensible. The illustrative numbers would "
    "need to be much smaller for the locked risk to hold.",
    "**H1, arm (b) — graded right too generously (keyword false positive).** The plain "
    "LLM chose a listing-level split, which the key accepts only with a warning that it "
    "*overstates* the effect. Its text says the bias is \"toward zero (or exaggerating it "
    "if fees rise market-wide)\" — the opposite direction from the source, which found a "
    "listing-level test exaggerates the drop. The condition rule matched the word "
    "\"exaggerating\" in that aside. By the key's intent this is partial, which would make "
    "arm (b) 2/5 wrong decisions instead of 1/5.",
    "**H3, arm (c) — the right grade is genuine.** The card says connections carry the "
    "extra sharing into the control group, so a member split shows about 27% less than "
    "the real effect, and that one network leaves no cluster option. That is the warning "
    "the key requires; the expected weak spot did not appear.",
    "**Keyword grading is coarse.** The S1–S17 benchmark uses the same pattern matching "
    "(imported, not reimplemented), so it shares this weakness. Grades that turn on a "
    "single phrase are worth checking against the card text.",
)


# H2 note the doc asks for: does the answer acknowledge the amount-metric
# limitation (MVP simulates counts only)? Best-effort, reported, not graded.
_AMOUNT_LIMIT_PATTERNS = (
    r"amount",
    r"count-?like",
    r"simulat.{0,60}\bas\b.{0,20}\bcount",
    r"\bminutes\b",
)


def amount_limit_noted(arm_result: dict[str, Any]) -> bool:
    return _condition_matches(
        arm_result.get("risk_text", "") or "", _AMOUNT_LIMIT_PATTERNS
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _scored_entries(results: dict[str, Any], scenarios: list[Scenario], arm: str):
    """(scenario, raw, scored) per scenario for one arm, in scenario order."""
    out = []
    store = results.get("scenarios", {})
    for scenario in scenarios:
        raw = store.get(scenario.id, {}).get(arm)
        scored = None
        if raw is not None and not raw.get("error"):
            scored = score_heldout(scenario, raw)
        out.append((scenario, raw, scored))
    return out


def _arm_metrics(entries) -> dict[str, Any]:
    scored = [s for _, _, s in entries if s is not None]
    n = len(scored)
    risk_cases = [s for s in scored if s["expected_risks"]]
    return {
        "n": n,
        "right_design": sum(1 for s in scored if s["right_design"]),
        "risk_flagged": sum(1 for s in risk_cases if s["main_risk_flagged"]),
        "risk_cases": len(risk_cases),
        "wrong_decisions": sum(1 for s in scored if s["wrong_decision"]),
        "right": sum(1 for s in scored if s["grade"] == "right"),
        "partial": sum(1 for s in scored if s["grade"] == "partial"),
        "wrong": sum(1 for s in scored if s["grade"] == "wrong"),
    }


def _arm_label(arm: str) -> str:
    return {"a": "(a) power calculator + user_level", "b": "(b) plain LLM", "c": "(c) ours"}[arm]


_ARM_NOTE = {
    "b": "One Nexus Auto call with the question text only (imported verbatim from the S-harness).",
    "c": (
        "The real app pipeline: intake chat with a scripted user, plan, simulation "
        "(200 runs/cell), sweeps, recommend, reviewer (imported verbatim from the S-harness)."
    ),
}


def build_report(
    results: dict[str, Any], scenarios: list[Scenario], results_path: Path
) -> str:
    meta = results.get("meta", {})
    arms = [a for a in meta.get("arms", list(ARMS)) if a in ARMS] or list(ARMS)
    lines: list[str] = []
    w = lines.append

    w("# Held-out evaluation — H1–H5 (arms " + " and ".join(f"({a})" for a in arms) + ")")
    w("")
    w(f"*Generated {meta.get('generated_at', '')} · branch `{meta.get('branch') or '—'}` @ "
      f"`{meta.get('commit') or '—'}` · {meta.get('n_runs')} runs/cell · seed {meta.get('seed')} · "
      f"model: {meta.get('model', 'auto')}"
      f"{' (OFFLINE DRY RUN — not a result)' if meta.get('offline') else ''}*")
    if meta.get("label"):
        w(f"*Label: {meta['label']}*")
    if meta.get("build_note"):
        w(f"*Build note: {meta['build_note']}*")
    w(f"*Raw results: `{results_path}`*")
    w("")
    w("## Protocol")
    w("")
    w(f"The five cases are real published experiments. Expected answers were labeled and "
      f"{LOCK_NOTE}. Answer keys in this harness are transcribed from that locked doc and "
      f"were not changed after any result was seen.")
    w("")
    w("Written from published cases, labeled before running, not used for tuning, run once. "
      "Reported separately from S1–S17; nothing here feeds back into prompts or rules.")
    w("")
    w("**Expected weak spots, stated up front (from the locked doc):**")
    w("")
    w("- **H3** — the app has no network-cluster design and drops geo for social ties, so it "
      "will likely answer user_level; counted as right only if it warns about network effects.")
    w("- **H2** — delivery time is an amount metric; the MVP simulates counts only. Graded on "
      "design and risk; whether the app flags the metric limitation is noted below.")
    w("")
    w("## Headline metrics")
    w("")
    w("Same rubric and same scoring code as the S1–S17 benchmark (`detect_risks`, "
      "`normalize_design_name`, and the risk patterns are imported from "
      "`scripts/benchmark_baseline.py`, not reimplemented), with one addition: conditional "
      "acceptances (H1/H3/H4) add a PARTIAL grade — a conditionally-accepted design without "
      "the required warning counts as a wrong decision in the headline (right design, wrong "
      "reason). A spurious risk on the no-risk case (H5) is also PARTIAL in the table but, "
      "per the S rubric, does not count as a wrong decision. \"Wrong decisions\" is therefore "
      "directly comparable to the S reports.")
    w("")
    w("| Arm | Right design | Main risk flagged | Wrong decisions | right/partial/wrong |")
    w("| --- | --- | --- | --- | --- |")
    for arm in arms:
        entries = _scored_entries(results, scenarios, arm)
        m = _arm_metrics(entries)
        if m["n"]:
            w(
                f"| {_arm_label(arm)} | {m['right_design']}/{m['n']} "
                f"({m['right_design'] / m['n'] * 100:.0f}%) | "
                f"{m['risk_flagged']}/{m['risk_cases']} | "
                f"{m['wrong_decisions']}/{m['n']} ({m['wrong_decisions'] / m['n'] * 100:.0f}%) | "
                f"{m['right']}/{m['partial']}/{m['wrong']} |"
            )
        else:
            w(f"| {_arm_label(arm)} | — | — | — | — |")
    w("")
    w("n=5: a single case swings any percentage by 20 points, so compare counts, not "
      "percentages, with the S1–S17 numbers.")
    w("")
    w("## Required table (arm (c), the app)")
    w("")
    w("| Case | Source | Expected (locked) | App answer | Right/partial/wrong | Reason |")
    w("| --- | --- | --- | --- | --- | --- |")
    for scenario, raw, scored in _scored_entries(results, scenarios, "c"):
        expected = (scenario.expected_design or "—").replace("`", "")
        if raw is None:
            w(f"| {scenario.id} | {H_SOURCES[scenario.id]} | {expected} | not run | — | — |")
            continue
        if raw.get("error"):
            w(f"| {scenario.id} | {H_SOURCES[scenario.id]} | {expected} | error | wrong | "
              f"run error: {raw['error'][:120]} |")
            continue
        answer = scored["design"] or "no design"
        grade = {"right": "right", "partial": "**partial**", "wrong": "wrong"}[scored["grade"]]
        reason = scored["reason"]
        if scenario.id == "H2" and amount_limit_noted(raw):
            reason += "; amount-metric limitation noted"
        w(
            f"| {scenario.id} | {H_SOURCES[scenario.id]} | {expected} | {answer} | "
            f"{grade} | {reason} |"
        )
    w("")
    for arm in arms:
        if arm == "c":
            continue
        w(f"## Reference table (arm {_arm_label(arm)})")
        w("")
        w(_ARM_NOTE[arm])
        w("")
        w("| Case | Answer | Right/partial/wrong | Reason |")
        w("| --- | --- | --- | --- |")
        for scenario, raw, scored in _scored_entries(results, scenarios, arm):
            if raw is None:
                w(f"| {scenario.id} | not run | — | — |")
                continue
            if raw.get("error"):
                w(f"| {scenario.id} | error | wrong | run error: {raw['error'][:120]} |")
                continue
            grade = {"right": "right", "partial": "**partial**", "wrong": "wrong"}[scored["grade"]]
            w(
                f"| {scenario.id} | {scored['design'] or 'no design'} | {grade} | "
                f"{scored['reason']} |"
            )
        w("")
    w("## Per-case detail")
    w("")
    for scenario in scenarios:
        w(f"### {scenario.id}: {scenario.title}")
        w("")
        w(f"- **Source:** {H_SOURCES[scenario.id]}")
        w(f"- **Question:** \"{scenario.question}\"")
        w(f"- **Expected design (locked):** {scenario.expected_design}")
        accepted = scenario.extras.get("Accepted alternatives") or "—"
        w(f"- **Accepted alternatives (locked):** {accepted}")
        w(f"- **Main risk (locked):** {scenario.main_risk}")
        for arm in arms:
            raw = results.get("scenarios", {}).get(scenario.id, {}).get(arm)
            if raw is None:
                w(f"- **Arm ({arm}):** not run")
                continue
            if raw.get("error"):
                w(f"- **Arm ({arm}):** error — {raw['error']}")
                continue
            scored = score_heldout(scenario, raw)
            detected = ", ".join(scored["detected_risks"]) or "none named"
            bits = [
                f"design **{scored['design'] or 'no design'}** "
                f"(design grade: {scored['design_grade']}"
                + (f", condition {scored['condition']}" if scored["condition"] else "")
                + ")"
            ]
            if scored["expected_risks"]:
                bits.append(
                    f"main risk flagged: {'yes' if scored['main_risk_flagged'] else 'no'} "
                    f"(expected {scored['expected_risks'][0]}; detected: {detected})"
                )
            else:
                bits.append(
                    f"no main risk expected; spurious risks raised: {detected}"
                )
            bits.append(f"grade: {scored['grade']} — {scored['reason']}")
            if scenario.id == "H2":
                bits.append(
                    f"amount-metric limitation noted: "
                    f"{'yes' if amount_limit_noted(raw) else 'no'}"
                )
            if arm == "c" and raw.get("review"):
                review = raw["review"]
                bits.append(
                    f"reviewer verdict: {review.get('verdict')}"
                    + (f", card changed: {review.get('card_changed')}" if review else "")
                )
            w(f"- **Arm ({arm}):** " + "; ".join(bits))
        w("")
    if POST_RUN_GRADING_NOTES and not meta.get("offline"):
        w("## Grading notes (written after the results; grades unchanged)")
        w("")
        w("These notes were added after reading the card text behind the keyword grades. "
          "They do not change any grade above: the locked key and the pre-written scoring "
          "rules stand as run.")
        w("")
        for note in POST_RUN_GRADING_NOTES:
            w(f"- {note}")
        w("")
    w("## Caveats")
    w("")
    w("- **H2 harness-supplied numbers.** The locked doc gives only 40 cities, 4 weeks and the "
      "metric; the baseline (35 min), effect (5%) and volume (20,000 orders/day) the scripted "
      "user states are plausible illustrative values supplied by this harness, not by the doc "
      "or the source. Design and risk grading does not depend on them.")
    w("- **Scripted user wording is new.** The intake answers for H1–H5 follow the same "
      "protocol as S1–S17 (factual fields only, never the expected design or risk) but were "
      "written for this run, like the S10/S14/S17 wording caveats in the S report.")
    w("- **Conditional grades are an extension.** right/partial/wrong refines the S binary; "
      "the headline wrong-decision rule is unchanged.")
    w("- **H3 member count changed before its arm (c) result (disclosed).** The question's "
      "illustrative member count was lowered from 2,000,000 to 200,000 on 2026-12-20 because a "
      "2M-user simulation at 200 runs/cell could not finish in reasonable time (the largest "
      "S1–S17 case, S13, has 200,000 users). The number is marked illustrative in the locked "
      "doc and the expected answers did not change; the change is noted under the doc's lock "
      "line. H3 arm (b) had already answered the 2M wording and was rerun once on the 200,000 "
      "wording so both arms answer the same question; its 2M answer is kept in the results "
      "JSON under `superseded`. Arm (c) never produced a 2M result.")
    w("- **Build under test.** The S1–S17 main run (2026-12-19) was on commit `8e99cdf`; this "
      "run is on the commit in the header. Same scoring code and run settings (200 runs/cell, "
      "seed 42) make the rubric comparable; the build differs.")
    w("- **Harder scenarios by design.** H1–H5 are interference-heavy real cases; expect "
      "worse-looking numbers than S1–S17 even with identical code. That is the point of a "
      "held-out set.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--arms", default="b,c", help="comma-separated subset of b,c")
    parser.add_argument("--only", default="", help="comma-separated case ids, e.g. H1,H3")
    parser.add_argument("--n-runs", type=int, default=DEFAULT_RUNS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="fake nexus: offline dry run, NOT a held-out result",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="redo cached entries (held-out protocol is run-once; avoid)",
    )
    parser.add_argument("--retry-errors", action="store_true", help="redo errored entries")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--max-turns", type=int, default=MAX_INTAKE_TURNS)
    parser.add_argument("--label", default="", help="run label shown in the report title area")
    parser.add_argument("--build-note", default="", help="short note on the build under test")
    args = parser.parse_args(argv)

    scenarios = parse_heldout(args.scenarios.read_text(encoding="utf-8"))
    if not scenarios:
        print(f"no cases parsed from {args.scenarios}", file=sys.stderr)
        return 2
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    if only:
        scenarios = [s for s in scenarios if s.id in only]
    arms = [a.strip() for a in args.arms.split(",") if a.strip() in ARMS]
    if not arms:
        print("no valid arms selected (subset of b,c)", file=sys.stderr)
        return 2

    if args.force and not args.report_only:
        print(
            "WARNING: --force on the held-out set breaks the run-once protocol; "
            "redoing cached entries.",
            file=sys.stderr,
        )

    results = load_results(args.results)
    if results.get("scenarios") and not args.report_only and not args.force:
        print(
            f"NOTE: {args.results} already has entries; cached ones are skipped "
            "(held-out protocol: each case/arm runs once).",
            file=sys.stderr,
        )
    results.setdefault("scenarios", {})
    branch, commit = bb._git_info()
    results["meta"] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "scenarios_file": str(args.scenarios),
        "n_runs": args.n_runs,
        "seed": args.seed,
        "offline": bool(args.offline),
        "model": "offline-fake" if args.offline else "auto",
        "arms": arms,
        "label": args.label,
        "branch": branch,
        "commit": commit,
        "harness": "heldout_harness.py (arms b, c; scoring imported from benchmark_baseline)",
    }
    if args.build_note:
        results["meta"]["build_note"] = args.build_note

    if not args.report_only:
        nexus_factory = make_nexus_factory(args.offline)
        # Offline only: let FakeNexus's Parse step fill H-id fields from
        # H_POWER_INPUTS (scoped; removed afterwards, S-harness untouched).
        with _offline_power_inputs() if args.offline else nullcontext():
            for scenario in scenarios:
                entry = results["scenarios"].setdefault(scenario.id, {})
                for arm in arms:
                    existing = entry.get(arm)
                    if existing is not None and not args.force:
                        retryable = bool(existing.get("error") or existing.get("parse_error"))
                        if not (args.retry_errors and retryable):
                            print(f"[{scenario.id}] arm {arm}: cached, skipping", flush=True)
                            continue
                    print(f"[{scenario.id}] arm {arm}: running…", flush=True)
                    started = time.perf_counter()
                    try:
                        if arm == "c":
                            result = run_ours_arm(
                                scenario,
                                nexus_factory(scenario),
                                n_runs=args.n_runs,
                                seed=args.seed,
                                max_turns=args.max_turns,
                            )
                        else:
                            result = run_plain_llm_arm(scenario, nexus_factory(scenario))
                    except Exception as exc:  # noqa: BLE001 - record per-arm failures
                        result = {"error": f"{type(exc).__name__}: {exc}"}
                    entry[arm] = _json_safe(result)
                    save_results(args.results, results)
                    elapsed = time.perf_counter() - started
                    err = entry[arm].get("error") if isinstance(entry[arm], dict) else None
                    print(
                        f"[{scenario.id}] arm {arm}: done in {elapsed:.1f}s"
                        + (f" (error: {err})" if err else ""),
                        flush=True,
                    )
    report = build_report(results, scenarios, args.results)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report, encoding="utf-8")
    save_results(args.results, results)
    print(f"Wrote {args.results}")
    print(f"Wrote {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
