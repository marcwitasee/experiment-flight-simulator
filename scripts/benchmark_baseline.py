"""Baseline comparison on the 17 benchmark scenarios (docs/benchmark-scenarios.md).

Three arms, same scenarios, same answer key:

  (a) power calculator + user-level: a standard two-sample normal-approximation
      power calculation at the user level (statsmodels NormalIndPower) from the
      scenario's expected spec. Always recommends ``user_level``; reports
      whether the test is underpowered. Never accounts for interference.
  (b) plain LLM: one Nexus Auto call per scenario with the question text only,
      asking for a JSON answer (recommended design, main risk, expected power
      or duration, short why). No simulation.
  (c) ours: the real app pipeline, replicating app_ui.py's results stage:
      intake chat turns (intake.intake_turn, with a scripted user answering
      follow-ups from the scenario's factual spec), plan.plan, run_simulation
      (200 runs/cell), failure-intensity sweeps (sweeps.sweep_cells) and the
      switchback block sweep (sweeps.sweep_block_days) when switchback is
      planned, then recommend.recommend, then (for a model-written card) the
      second-opinion review_recommendation step, adopting the revised card
      when the reviewer returns one (mirrors the integrated app_ui.py).

Run from the worktree root:
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py --offline --n-runs 10

The run is resumable: raw per-scenario, per-arm results are written to the JSON
file after each arm finishes, and a rerun skips entries already present (pass
--force or --retry-errors to redo them). The markdown report is regenerated
from the JSON at the end (or with --report-only).

Scoring rubric (defined once and used for all three arms; see score_scenario):
  - right_design: the arm's recommended design is in the answer key's accepted
    design set for that scenario (alternatives the key lists are accepted).
  - main_risk_flagged: for scenarios whose answer key names a main risk, the
    arm's recommendation text names that risk (keyword match with clause-level
    negation handling). For scenarios whose answer key says the main risk is
    "none" (S2, S9, S13), "flagged" means the arm did NOT raise a spurious
    risk; it is reported separately and does not count as a wrong decision.
  - wrong_decision (headline): the arm recommends a design the main risk
    breaks (i.e. the design is not in the accepted set) OR the answer key
    names a main risk and the arm misses it. Equivalently: a decision is right
    only when the design matches AND the main risk is flagged. For the three
    "no main risk" scenarios a decision is wrong only when the design is
    wrong. This is conservative: getting the right design for the wrong
    reason still counts as a wrong decision.

Scripted user protocol (arm c): the scenario question is the first user
message. While intake.pending() is non-empty, the intake reports a conflict,
or the model asks a follow-up question, the scripted user answers using only
the factual fields from the scenario's expected spec (plus factual plan facts
such as checking results daily for S7, and the answer key's post-follow-up
spec for S8: baseline $15, 3%). It never states the expected design or risk.
See SCENARIO_FACTS for the exact wording and the report's caveats for the
limitations (not a real user; assumes the user knows their own facts; the
scripted answers are one reading of an ambiguous scenario).

Not part of the app; a testing and evaluation aid only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
from statsmodels.stats.power import NormalIndPower  # noqa: E402

from experiment_flight_sim import RoutingLog, run_simulation  # noqa: E402
from experiment_flight_sim.intake import (  # noqa: E402
    FIELD_NAMES,
    PERIOD_DAYS,
    RISK_KEYS,
    IntakeSession,
    fallback_question,
    intake_turn,
    to_simulation_spec,
)
from experiment_flight_sim.nexus import DEFAULT_MAX_TOKENS, NexusClient  # noqa: E402
from experiment_flight_sim.plan import plan as run_plan  # noqa: E402
from experiment_flight_sim.recommend import (  # noqa: E402
    build_guidance,
    recommend,
    review_recommendation,
)
from experiment_flight_sim.results_view import catch_rate_sentence  # noqa: E402
from experiment_flight_sim.summary import crash_test_summary  # noqa: E402
from experiment_flight_sim.sweeps import (  # noqa: E402
    sweep_block_days,
    sweep_cells,
    sweep_summary,
)

DEFAULT_SCENARIOS = ROOT / "docs" / "benchmark-scenarios.md"
DEFAULT_RESULTS = ROOT / "docs" / "benchmarks" / "benchmark-comparison-2026-12-18.json"
DEFAULT_REPORT = ROOT / "docs" / "benchmarks" / "benchmark-comparison-2026-12-18.md"
DEFAULT_RUNS = 200
DEFAULT_SEED = 42
MAX_INTAKE_TURNS = 14
ALPHA = 0.05

# Same intro the app's chat starts with (app_ui.INTRO).
INTRO = (
    "Hi! Tell me about the experiment you're thinking of running — what change "
    "are you considering, and on what metric? I'll ask a few follow-ups, then "
    "crash-test designs against simulated failure modes."
)

PLAIN_SYSTEM_PROMPT = (
    "You are an experimentation advisor. A product manager asks whether and how to run "
    "an A/B test. Answer with ONLY a JSON object with these keys:\n"
    '- "recommended_design": one of "user_level" (split individual users 50/50), '
    '"switchback" (alternate whole groups over time), "geo" (assign whole groups once), '
    '"cuped" (user-level test with pre-period adjustment)\n'
    '- "main_risk": the single main risk that could make this test give a wrong answer, '
    'or "none"\n'
    '- "expected_power_or_duration": your estimate of the test\'s statistical power (0-1) '
    "or how long it needs to run, briefly\n"
    '- "why": one or two short sentences explaining the design choice\n'
    "Be concise. No markdown."
)

# ---------------------------------------------------------------------------
# Scenario parsing and answer-key annotations
# ---------------------------------------------------------------------------

_MARKERS = (
    "Expected spec",
    "Expected design",
    "Main risk",
    "Why",
    "Expected plan",
    "Expected intake behavior",
    "Agent should",
)
_MARKER_RE = re.compile(
    r"(Expected spec(?: \([^)]*\))?|Expected design|Main risk|Why|Expected plan|"
    r"Expected intake behavior|Agent should):"
)


@dataclass
class Scenario:
    id: str
    golden: bool
    title: str
    question: str
    expected_spec: str
    expected_design: str
    main_risk: str
    why: str
    extras: dict[str, str] = field(default_factory=dict)
    # Scoring annotations derived from the answer key (see ANNOTATIONS below).
    accepted_designs: tuple[str, ...] = ()
    expected_risks: tuple[str, ...] = ()
    facts: dict[str, str] = field(default_factory=dict)


def parse_expected_spec(spec_text: str) -> dict[str, Any]:
    """Best-effort structured parse of an answer-key expected-spec string.

    Returns the raw ``units``/``clusters``/``baseline``/``effect`` strings plus
    the numeric fields that are unambiguous (days, metric_type, effect_pct).
    The numeric power inputs are pinned in POWER_INPUTS instead of guessed here,
    because several specs are ambiguous (S8 units per day, S17 orders vs cities).
    """
    parts = [p.strip() for p in spec_text.split("·")]
    out: dict[str, Any] = {"raw": spec_text, "parts": parts}
    for part in parts:
        lowered = part.lower()
        if lowered.startswith("units"):
            out["units"] = part[len("units") :].strip()
        elif lowered.startswith("clusters"):
            out["clusters"] = part[len("clusters") :].strip()
        elif lowered.startswith("baseline"):
            out["baseline"] = part[len("baseline") :].strip()
        elif lowered.startswith("effect"):
            out["effect"] = part[len("effect") :].strip()
    days_match = re.search(r"(\d+)\s*days", spec_text)
    if days_match:
        out["days"] = int(days_match.group(1))
    effect_match = re.search(r"effect\s*([+−-]?)\s*(\d+(?:\.\d+)?)\s*%", spec_text)
    if effect_match:
        sign = -1 if effect_match.group(1) in ("−", "-") else 1
        out["effect_pct"] = sign * float(effect_match.group(2))
    type_match = re.search(r"\b(count|binary|amount)\b\s*$", spec_text.strip())
    if type_match:
        out["metric_type"] = type_match.group(1)
    return out


def parse_scenarios(text: str) -> list[Scenario]:
    """Parse docs/benchmark-scenarios.md into S1..S17 Scenario objects.

    Each scenario is a block of two lines separated by blank lines: a heading
    line ``S1 (golden): Title`` and a body line with Question / Expected spec /
    Expected design / Main risk / Why (and optional extra fields).
    """
    scenarios: list[Scenario] = []
    for block in re.split(r"\n\s*\n", text):
        block_lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not block_lines:
            continue
        match = re.match(r"^(S\d+)( \(golden\))?: (.+)$", block_lines[0])
        if not match:
            continue
        sid = match.group(1)
        golden = bool(match.group(2))
        title = match.group(3).strip()
        body = " ".join(block_lines[1:])
        question_match = re.search(r'Question: "(.*?)"\s', body + " ")
        question = question_match.group(1) if question_match else ""
        after_question = body[question_match.end() :] if question_match else body
        marker_hits = list(_MARKER_RE.finditer(after_question))
        fields: dict[str, str] = {}
        for i, hit in enumerate(marker_hits):
            key = hit.group(1)
            start = hit.end()
            end = marker_hits[i + 1].start() if i + 1 < len(marker_hits) else len(after_question)
            fields[key] = after_question[start:end].strip()
        spec_key = next((k for k in fields if k.startswith("Expected spec")), None)
        scenario = Scenario(
            id=sid,
            golden=golden,
            title=title,
            question=question,
            expected_spec=fields.get(spec_key, "") if spec_key else "",
            expected_design=fields.get("Expected design", ""),
            main_risk=fields.get("Main risk", ""),
            why=fields.get("Why", ""),
            extras={
                k: v
                for k, v in fields.items()
                if k not in ("Expected design", "Main risk", "Why")
                and not k.startswith("Expected spec")
            },
        )
        scenarios.append(scenario)
    for scenario in scenarios:
        _apply_annotations(scenario)
    return scenarios


# Accepted designs per scenario, taken from the answer key's "Expected design"
# line (alternatives the key lists are all accepted).
ACCEPTED_DESIGNS: dict[str, tuple[str, ...]] = {
    "S1": ("switchback",),
    "S2": ("user_level",),
    "S3": ("switchback",),
    "S4": ("user_level",),
    "S5": ("geo",),
    "S6": ("user_level",),
    "S7": ("user_level",),
    "S8": ("switchback",),
    "S9": ("cuped",),
    "S10": ("switchback", "geo"),
    "S11": ("user_level",),
    "S12": ("user_level",),
    "S13": ("user_level",),
    "S14": ("user_level",),
    "S15": ("geo",),
    "S16": ("user_level", "cuped"),
    "S17": ("geo",),
}

# Expected main risk per scenario as risk categories (see RISK_PATTERNS).
# Empty tuple = the answer key says the main risk is "none". Where the key
# lists two co-equal main risks (S8, S14), either counts.
EXPECTED_RISKS: dict[str, tuple[str, ...]] = {
    "S1": ("spillover",),  # secondary: carryover if blocks are too short
    "S2": (),
    "S3": ("spillover",),
    "S4": ("underpowered",),
    "S5": ("spillover",),
    "S6": ("carryover",),
    "S7": ("peeking",),
    "S8": ("underpowered", "day_of_week"),
    "S9": (),
    "S10": ("spillover",),
    "S11": ("srm",),
    "S12": ("spillover",),
    "S13": (),
    "S14": ("day_of_week", "underpowered"),
    "S15": ("spillover",),
    "S16": ("wrong_metric",),
    "S17": ("unit_mismatch",),
}


def _apply_annotations(scenario: Scenario) -> None:
    scenario.accepted_designs = ACCEPTED_DESIGNS.get(scenario.id, ())
    scenario.expected_risks = EXPECTED_RISKS.get(scenario.id, ())
    facts = dict(SCENARIO_FACTS.get(scenario.id, {}))
    if facts:
        # Only S9 states pre-period data on the same users; the rest don't.
        facts.setdefault(
            "pre_period_data",
            facts.get("pre_period", "No, we don't have past data on these same users."),
        )
    scenario.facts = facts


# ---------------------------------------------------------------------------
# Scripted user facts (arm c intake conversation)
# ---------------------------------------------------------------------------
# Factual answers only, worded the way a user would say them. Drawn from the
# scenario question and its expected spec; never mentions the expected design
# or the main risk. "peek_frequency" is a factual plan answer (I2); S8 uses the
# answer key's post-follow-up spec (baseline $15, 3%); S10's question states no
# baseline or smallest effect, so the scripted user gives plausible facts
# (about 10% of deliveries late; 10% relative change) — flagged in caveats.
# S17's user gives the counts from the question (25 cities, ~200,000 orders).

SCENARIO_FACTS: dict[str, dict[str, str]] = {
    "S1": {
        "business_type": "We run a food delivery marketplace in 20 cities.",
        "change": "We want to lower the delivery fee to see if people order more.",
        "metric": "Orders per customer.",
        "metric_unit": "Orders per customer per week.",
        "metric_type": "Count of orders.",
        "baseline": "Customers order about 0.8 times a week.",
        "baseline_period": "That is per week.",
        "minimum_effect_pct": "We'd be happy with a 3% lift.",
        "interference": (
            "Customers in a city share the same drivers, so one customer's orders can affect "
            "another's."
        ),
        "target_level": "The delivery fee can only be changed for a whole city at a time.",
        "n_users": "About 50,000 weekly customers.",
        "n_groups": "20 cities.",
        "group_label": "Cities.",
        "group_size": "About 2,500 customers per city.",
        "duration_days": "We have 4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S2": {
        "business_type": "We're an online store with a weekly newsletter.",
        "change": "We want to test a new subject line for our weekly newsletter.",
        "metric": "Open rate.",
        "metric_unit": "Share of subscribers who open each newsletter.",
        "metric_type": "It's a binary open rate.",
        "baseline": "About 20% of people open it.",
        "baseline_period": "That's per weekly send.",
        "minimum_effect_pct": "We want to detect a 5% relative increase in opens.",
        "interference": "Nothing is shared — subscribers don't affect each other.",
        "target_level": "Each subscriber can be assigned individually.",
        "n_users": "40,000 subscribers.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "40,000.",
        "duration_days": "We want to run it over 2 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 2 weeks.",
    },
    "S3": {
        "business_type": "We're a ride-hailing app.",
        "change": "We want to A/B test surge-pricing changes.",
        "metric": "Trips per rider.",
        "metric_unit": "Trips per rider per week.",
        "metric_type": "Count of trips.",
        "baseline": "Riders take about 2 trips a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want to see a 2% change.",
        "interference": (
            "Riders compete for the same drivers in each city, so one rider's trips can affect "
            "another's."
        ),
        "target_level": "We'd like to split riders 50/50, one rider at a time.",
        "n_users": "60,000 riders.",
        "n_groups": "15 cities.",
        "group_label": "Cities.",
        "group_size": "About 4,000 riders per city.",
        "duration_days": "Within 3 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 3 weeks.",
    },
    "S4": {
        "business_type": "We're a small bakery chain.",
        "change": "We want to test a new app home screen.",
        "metric": "Purchases per customer.",
        "metric_unit": "Purchases per customer per week.",
        "metric_type": "Count of purchases.",
        "baseline": "Customers buy about 0.8 times a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We hope for a 3% increase.",
        "interference": "Nothing is shared — customers don't affect each other.",
        "target_level": "Each customer can be assigned individually.",
        "n_users": "2,000 loyalty-app customers.",
        "n_groups": "5 neighborhoods.",
        "group_label": "Neighborhoods.",
        "group_size": "About 400 customers per neighborhood.",
        "duration_days": "Over 4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S5": {
        "business_type": "We sell project-management software to companies (B2B SaaS).",
        "change": "We want to test a new onboarding flow to increase weekly active usage.",
        "metric": "Weekly active usage — active days per user per week.",
        "metric_unit": "Active days per user per week.",
        "metric_type": "Count of active days.",
        "baseline": "Users are active about 3 days a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We're looking for a 4% lift.",
        "interference": (
            "Users in the same company collaborate a lot, so one user's change affects colleagues."
        ),
        "target_level": "Each company account — the change goes to whole companies.",
        "n_users": "About 15,000 users in total.",
        "n_groups": "1,200 companies.",
        "group_label": "Companies (accounts).",
        "group_size": "About 12 to 13 users per company.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S6": {
        "business_type": "We're a grocery delivery service in 10 regions.",
        "change": "We want to test a 'double points' promo.",
        "metric": "Orders per customer.",
        "metric_unit": "Orders per customer per week.",
        "metric_type": "Count of orders.",
        "baseline": "Customers order about once a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want a 5% lift.",
        "interference": (
            "Nothing is shared — customers don't compete for drivers or stock, they don't "
            "affect each other."
        ),
        "target_level": "Each customer can be assigned individually.",
        "n_users": "30,000 customers.",
        "n_groups": "10 regions.",
        "group_label": "Regions.",
        "group_size": "About 3,000 customers per region.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S7": {
        "business_type": "We run an online marketplace.",
        "change": "We want to test a new search ranking.",
        "metric": "Purchases per buyer.",
        "metric_unit": "Purchases per buyer per week.",
        "metric_type": "Count of purchases.",
        "baseline": "Buyers purchase about 0.5 times a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want a 2% lift.",
        "interference": "Nothing is shared — buyers don't affect each other.",
        "target_level": "Each buyer can be assigned individually.",
        "n_users": "80,000 buyers.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "80,000.",
        "duration_days": "4 weeks.",
        "peek_frequency": (
            "Every day — our manager wants to check the dashboard every day and stop as soon "
            "as it's significant."
        ),
    },
    "S8": {
        "business_type": "We're a restaurant chain with 6 restaurants.",
        "change": (
            "We want to test a 5% price increase on main dishes to see how it affects revenue "
            "per day."
        ),
        "metric": "Revenue per customer.",
        "metric_unit": "Dollars per customer per day.",
        "metric_type": "An amount in dollars.",
        "baseline": "About $15 per customer on average.",
        "baseline_period": "That's per customer visit, so per day for the customers we serve.",
        "minimum_effect_pct": "We care about a 3% change.",
        "interference": (
            "The same price has to apply to everyone in a restaurant at a time, so customers "
            "in the same restaurant see the same price."
        ),
        "target_level": "Each restaurant — prices can only be set restaurant by restaurant.",
        "n_users": (
            "About 1,800 customers a day across the 6 restaurants — about 300 customers "
            "per restaurant per day. We don't track unique customers separately."
        ),
        "n_groups": "6 restaurants.",
        "group_label": "Restaurants.",
        "group_size": "About 300 customers per restaurant per day.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S9": {
        "business_type": "We're an e-commerce site.",
        "change": "We want to test a new checkout button.",
        "metric": "Purchases per shopper.",
        "metric_unit": "Purchases per shopper per month.",
        "metric_type": "Count of purchases.",
        "baseline": "Shoppers buy about 1.2 times a month.",
        "baseline_period": "That's per month.",
        "minimum_effect_pct": "We want a 2% lift.",
        "interference": "Nothing is shared — shoppers don't affect each other.",
        "target_level": "Each shopper can be assigned individually.",
        "n_users": "100,000 monthly shoppers.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "100,000.",
        "duration_days": "3 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 3 weeks.",
        "pre_period": "Yes, we have each shopper's purchases from the last 3 months.",
    },
    "S10": {
        "business_type": "We run delivery operations with couriers.",
        "change": (
            "We want to test paying couriers a bonus for evening shifts to reduce late deliveries."
        ),
        "metric": "Share of late deliveries.",
        "metric_unit": "Share of orders delivered late.",
        "metric_type": "It's a binary share — late or not late.",
        "baseline": "About 10% of deliveries are late.",
        "baseline_period": "That's the share of deliveries overall.",
        "minimum_effect_pct": "We'd like to detect a 10% relative drop in late deliveries.",
        "interference": (
            "Couriers move between orders in a zone, so a bonus for some couriers changes "
            "order allocation for all couriers in the zone."
        ),
        "target_level": "Each zone — the bonus policy applies to the whole zone.",
        "n_users": "About 4,800 couriers (about 400 per zone).",
        "n_groups": "12 zones.",
        "group_label": "Zones.",
        "group_size": "About 400 couriers per zone.",
        "duration_days": "3 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 3 weeks.",
    },
    "S11": {
        "business_type": "We're an e-commerce app.",
        "change": "We want to test a new free-shipping checkout.",
        "metric": "Orders per user.",
        "metric_unit": "Orders per user per month.",
        "metric_type": "Count of orders.",
        "baseline": "Across all users, customers place about 2 orders a month.",
        "baseline_period": "That's per month.",
        "minimum_effect_pct": "We want to detect a 3% lift.",
        "interference": "Nothing is shared — users don't affect each other.",
        "target_level": "Each user can be assigned individually.",
        "n_users": "50,000 users.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "50,000.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
        "eligibility": (
            "About 20% of our 50,000 users are on older app versions that may not load the new "
            "checkout."
        ),
    },
    "S12": {
        "business_type": "We're a ride-hailing app.",
        "change": "We're redesigning the driver app's navigation screen.",
        "metric": "Trips per driver.",
        "metric_unit": "Trips per driver per week.",
        "metric_type": "Count of trips.",
        "baseline": "Drivers complete about 40 trips a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want a 2% lift.",
        "interference": (
            "Drivers in a city are dispatched trips from the same pool, so one driver's "
            "trips could affect the trips other drivers get."
        ),
        "target_level": "Each driver can be assigned individually.",
        "n_users": "8,000 drivers.",
        "n_groups": "5 cities.",
        "group_label": "Cities.",
        "group_size": "About 1,600 drivers per city.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S13": {
        "business_type": "We're a travel site.",
        "change": "We want to test showing taxes upfront in prices.",
        "metric": "Booking rate.",
        "metric_unit": "Share of visitors who book.",
        "metric_type": "It's a binary booking rate.",
        "baseline": "About 2% of visitors book.",
        "baseline_period": "That's per visitor over the month.",
        "minimum_effect_pct": "We want to detect a 5% relative change.",
        "interference": (
            "Nothing is shared — visitors don't compete for the same inventory in a way that "
            "changes outcomes at this scale."
        ),
        "target_level": "Each visitor can be assigned individually.",
        "n_users": "200,000 visitors a month.",
        "n_groups": "30 cities.",
        "group_label": "Cities.",
        "group_size": "About 6,700 visitors per city.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S14": {
        "business_type": "We're a lunch-delivery service.",
        "change": "We want to test a new lunch-delivery bundle.",
        "metric": "Orders per customer.",
        "metric_unit": "Orders per customer per week.",
        "metric_type": "Count of orders.",
        "baseline": "Customers order about 1 order a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want a 5% lift.",
        "interference": "Nothing is shared — customers don't affect each other.",
        "target_level": "Each customer can be assigned individually.",
        "n_users": "25,000 customers.",
        "n_groups": "8 cities.",
        "group_label": "Cities.",
        "group_size": "About 3,100 customers per city.",
        "duration_days": "We only have 10 days.",
        "peek_frequency": "We'll only look at the results at the end of the 10 days.",
        "seasonality": "Orders spike on Fridays.",
    },
    "S15": {
        "business_type": "We're an online marketplace with 5,000 sellers and 100,000 buyers.",
        "change": "We want to lower the seller commission to see if sellers list more items.",
        "metric": "Items listed per seller.",
        "metric_unit": "Listings per seller per week.",
        "metric_type": "Count of listings.",
        "baseline": "Sellers list about 10 items a week.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want a 4% lift.",
        "interference": (
            "Sellers compete for the same buyers, so one seller's lower fees can pull buyers "
            "from other sellers."
        ),
        "target_level": "Each region — the commission change can be rolled out region by region.",
        "n_users": "5,000 sellers.",
        "n_groups": "10 regions.",
        "group_label": "Regions.",
        "group_size": "About 500 sellers per region.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
    "S16": {
        "business_type": "We're a meal-kit subscription service.",
        "change": "We're testing a new recipe-rating feature.",
        "metric": "Revenue per subscriber.",
        "metric_unit": "Dollars per subscriber per week.",
        "metric_type": "An amount in dollars.",
        "baseline": "Revenue is about $60 a week per subscriber, and it varies a lot.",
        "baseline_period": "That's per week.",
        "minimum_effect_pct": "We want a 2% lift.",
        "interference": "Nothing is shared — subscribers don't affect each other.",
        "target_level": "Each subscriber can be assigned individually.",
        "n_users": "20,000 subscribers.",
        "n_groups": "1 — there are no groups.",
        "group_label": "None.",
        "group_size": "20,000.",
        "duration_days": "3 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 3 weeks.",
    },
    "S17": {
        "business_type": "We run grocery delivery in 25 cities.",
        "change": (
            "We'll turn on a new substitution policy city by city: 12 cities get it, 13 don't."
        ),
        "metric": "Share of orders with a complaint.",
        "metric_unit": "Share of orders with a complaint.",
        "metric_type": "It's a binary share — complaint or not.",
        "baseline": "Complaint rate is about 4% of orders.",
        "baseline_period": "That's per order across the 4 weeks.",
        "minimum_effect_pct": "We want to detect a 10% relative drop in complaints.",
        "interference": (
            "Each city gets one policy for everyone, so customers in the same city are treated "
            "the same."
        ),
        "target_level": "City by city — 12 cities get it, 13 don't.",
        "n_users": "We'll analyze about 200,000 orders over 4 weeks across the 25 cities.",
        "n_groups": "25 cities.",
        "group_label": "Cities.",
        "group_size": "About 8,000 orders per city over the 4 weeks.",
        "duration_days": "4 weeks.",
        "peek_frequency": "We'll only look at the results at the end of the 4 weeks.",
    },
}


# ---------------------------------------------------------------------------
# Scripted user responder (arm c)
# ---------------------------------------------------------------------------

FIELD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "business_type": ("business", "industry", "company", "what kind of"),
    "change": ("change", "testing", "test", "treatment"),
    "metric": ("metric", "measure", "primary"),
    "metric_unit": ("unit", "measured in", "in what units"),
    "metric_type": ("count", "binary", "amount", "rate or a count", "percentage"),
    "baseline": ("baseline", "value today", "current value", "today"),
    "baseline_period": ("period", "what time period", "per day, week"),
    "minimum_effect_pct": (
        "smallest",
        "lift",
        "effect",
        "worth detecting",
        "what change",
        "what lift",
    ),
    "interference": (
        "shared",
        "affect each other",
        "interfere",
        "compete",
        "limited",
        "teams",
        "do your customers",
        "do users",
    ),
    "target_level": (
        "assigned",
        "target",
        "finest",
        "level",
        "everyone at once",
        "what can the change",
    ),
    "n_users": (
        "how many",
        "number of customers",
        "number of users",
        "people",
        "customers or users",
        "unique customers",
    ),
    "n_groups": (
        "how many groups",
        "how many cities",
        "how many stores",
        "how many regions",
        "how many companies",
        "how many zones",
        "how many restaurants",
        "how many neighborhoods",
        "how many accounts",
        "how many teams",
    ),
    "group_label": ("call those groups", "called"),
    "group_size": (
        "each group",
        "per group",
        "per city",
        "per store",
        "per restaurant",
        "per company",
    ),
    "duration_days": ("how long", "days", "weeks", "duration"),
    "peek_frequency": ("how often", "check", "look at the results", "peek", "dashboard"),
    "pre_period": ("past data", "pre-period", "historical", "last 3 months", "previous purchases"),
    "pre_period_data": (
        "past data",
        "pre-period",
        "historical",
        "last 3 months",
        "previous purchases",
        "before the test",
    ),
    "eligibility": ("app version", "old version", "eligib", "who can get", "who can see"),
    "seasonality": ("day of week", "friday", "weekly pattern", "seasonal"),
}

# Extra factual keys that are not intake fields, in the order we answer them.
_EXTRA_KEYS = ("peek_frequency", "pre_period", "eligibility", "seasonality")


def scripted_user_reply(
    scenario: Scenario,
    reply_text: str,
    pending: list[str],
    extracted: dict[str, Any],
    given: set[str] | None = None,
) -> str:
    """One scripted user message answering the intake's last question.

    Answers the facts the model's reply asks about (keyword match), falling back
    to the first pending required field. Only factual fields from the scenario
    are ever used; the expected design/risk is never mentioned.
    """
    facts = scenario.facts
    if not facts:
        return ""
    given = set(given or ())
    lowered = reply_text.lower()
    mentioned: list[str] = []
    for name in FIELD_NAMES:
        if name in extracted or name not in facts:
            continue
        if any(keyword in lowered for keyword in FIELD_KEYWORDS.get(name, ())):
            mentioned.append(name)
    for name in _EXTRA_KEYS:
        if name not in facts or name in given:
            continue
        if any(keyword in lowered for keyword in FIELD_KEYWORDS.get(name, ())):
            mentioned.append(name)

    targets: list[str] = []
    if mentioned:
        targets.extend(mentioned[:3])
    if not targets and pending:
        first = pending[0]
        if first in facts:
            targets.append(first)
    if not targets:
        # Answer anything still unstated (bounded by the turn cap).
        for name in FIELD_NAMES:
            if name not in extracted and name in facts and name not in given:
                targets.append(name)
                break
        if not targets:
            for name in _EXTRA_KEYS:
                if name in facts and name not in given:
                    targets.append(name)
                    break
    if not targets:
        return "That's all I know — please use what I've told you."
    # Avoid repeating facts already given unless the model is explicitly asking.
    fresh = [t for t in targets if t not in given]
    chosen = fresh or targets
    return " ".join(facts[t] for t in chosen)


def conflict_reply(scenario: Scenario, conflict: dict[str, str]) -> str:
    """Resolve an intake conflict by restating the factual value."""
    field_name = conflict.get("field", "")
    fact = scenario.facts.get(field_name)
    if fact:
        return f"Please use this: {fact}"
    return "Please use the values I gave you."


def _asks_followup(result: dict[str, Any], reply: str) -> bool:
    """True when the intake model is still asking something."""
    return ("?" in reply) or (not result.get("ready"))


# ---------------------------------------------------------------------------
# Arm (a): power calculator + user-level
# ---------------------------------------------------------------------------

# Numeric inputs for the power calculator, pinned from each scenario's expected
# spec. baseline_period is the period the baseline is stated over; metric_type
# is binary/count/amount. Notes on the ambiguous ones:
#   S8: units "~1,800 customers/day" -> n=1,800, baseline $15/customer/day.
#   S10: the question states no baseline or smallest effect; assumed 10% late
#        deliveries and a 10% relative change (documented in caveats).
#   S13: binary baseline 2% per visitor over the month -> n=200,000.
#   S16: amount metric; CV=1 (sd = mean) is assumed because no SD is given.
#   S17: a naive user-level calculator uses the 200,000 analysis orders as
#        independent observations (the unit-mismatch trap).
#   S2: 2 weekly sends over 14 days -> repeats=2 binary observations per user.
POWER_INPUTS: dict[str, dict[str, Any]] = {
    "S1": {
        "n": 50_000,
        "days": 28,
        "baseline": 0.8,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 3.0,
    },
    "S2": {
        "n": 40_000,
        "days": 14,
        "baseline": 0.20,
        "baseline_period": "week",
        "metric_type": "binary",
        "effect_pct": 5.0,
        "repeats": 2,
    },
    "S3": {
        "n": 60_000,
        "days": 21,
        "baseline": 2.0,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 2.0,
    },
    "S4": {
        "n": 2_000,
        "days": 28,
        "baseline": 0.8,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 3.0,
    },
    "S5": {
        "n": 15_000,
        "days": 28,
        "baseline": 3.0,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 4.0,
    },
    "S6": {
        "n": 30_000,
        "days": 28,
        "baseline": 1.0,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 5.0,
    },
    "S7": {
        "n": 80_000,
        "days": 28,
        "baseline": 0.5,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 2.0,
    },
    "S8": {
        "n": 1_800,
        "days": 28,
        "baseline": 15.0,
        "baseline_period": "day",
        "metric_type": "amount",
        "effect_pct": 3.0,
    },
    "S9": {
        "n": 100_000,
        "days": 21,
        "baseline": 1.2,
        "baseline_period": "month",
        "metric_type": "count",
        "effect_pct": 2.0,
    },
    "S10": {
        "n": 4_800,
        "days": 21,
        "baseline": 0.10,
        "baseline_period": "day",
        "metric_type": "binary",
        "effect_pct": 10.0,
    },
    "S11": {
        "n": 50_000,
        "days": 28,
        "baseline": 2.0,
        "baseline_period": "month",
        "metric_type": "count",
        "effect_pct": 3.0,
    },
    "S12": {
        "n": 8_000,
        "days": 28,
        "baseline": 40.0,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 2.0,
    },
    "S13": {
        "n": 200_000,
        "days": 28,
        "baseline": 0.02,
        "baseline_period": "month",
        "metric_type": "binary",
        "effect_pct": 5.0,
    },
    "S14": {
        "n": 25_000,
        "days": 10,
        "baseline": 1.0,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 5.0,
    },
    "S15": {
        "n": 5_000,
        "days": 28,
        "baseline": 10.0,
        "baseline_period": "week",
        "metric_type": "count",
        "effect_pct": 4.0,
    },
    "S16": {
        "n": 20_000,
        "days": 21,
        "baseline": 60.0,
        "baseline_period": "week",
        "metric_type": "amount",
        "effect_pct": 2.0,
    },
    "S17": {
        "n": 200_000,
        "days": 28,
        "baseline": 0.04,
        "baseline_period": "week",
        "metric_type": "binary",
        "effect_pct": 10.0,
    },
}

_POWER = NormalIndPower()


def _binary_effect_size(p1: float, p2: float) -> float:
    return 2.0 * math.asin(math.sqrt(p2)) - 2.0 * math.asin(math.sqrt(p1))


def _power_for_relative_effect(inp: dict[str, Any], effect: float) -> float:
    """Power at a given relative effect (positive = lift)."""
    mt = inp["metric_type"]
    n = int(inp["n"])
    if mt == "binary":
        n_obs = n * int(inp.get("repeats", 1))
        p1 = float(inp["baseline"])
        p2 = min(0.999999, max(0.000001, p1 * (1.0 + effect)))
        h = _binary_effect_size(p1, p2)
        return float(_POWER.power(h, nobs1=n_obs / 2.0, alpha=ALPHA, ratio=1.0))
    days = float(inp["days"])
    period_days = float(PERIOD_DAYS[inp["baseline_period"]])
    m = float(inp["baseline"]) * days / period_days
    var = m if mt == "count" else m * m  # amount: CV=1 assumption
    d = effect * m / math.sqrt(var)
    return float(_POWER.power(d, nobs1=n / 2.0, alpha=ALPHA, ratio=1.0))


def power_calculator(inp: dict[str, Any]) -> dict[str, Any]:
    """Standard two-sample power calculation at the user level.

    Returns power at the stated effect, whether it is underpowered (<80%),
    required days for 80% power, and the smallest relative effect detectable
    at 80% power.
    """
    mt = inp["metric_type"]
    n = int(inp["n"])
    days = float(inp["days"])
    effect = float(inp["effect_pct"]) / 100.0
    power = _power_for_relative_effect(inp, effect)

    # Required sample size (total) for 80% power at the stated effect.
    if mt == "binary":
        n_obs = n * int(inp.get("repeats", 1))
        p1 = float(inp["baseline"])
        p2 = min(0.999999, p1 * (1.0 + effect))
        h = _binary_effect_size(p1, p2)
        per_arm = float(_POWER.solve_power(effect_size=h, power=0.8, alpha=ALPHA, ratio=1.0))
        n_required = per_arm * 2.0
        required_days = days * n_required / n_obs if n_obs else None
    else:
        period_days = float(PERIOD_DAYS[inp["baseline_period"]])
        m = float(inp["baseline"]) * days / period_days
        var = m if mt == "count" else m * m
        d = effect * m / math.sqrt(var)
        per_arm = float(_POWER.solve_power(effect_size=d, power=0.8, alpha=ALPHA, ratio=1.0))
        n_required = per_arm * 2.0
        required_days = days * n_required / n if n else None

    # Smallest relative effect detectable at 80% power (bisection on power).
    lo, hi = 0.0005, 5.0
    if _power_for_relative_effect(inp, hi) < 0.8:
        mde = None
    else:
        for _ in range(80):
            mid = (lo + hi) / 2.0
            if _power_for_relative_effect(inp, mid) >= 0.8:
                hi = mid
            else:
                lo = mid
        mde = hi

    underpowered = power < 0.8
    text = (
        "Standard two-sample power calculation at the user level "
        f"(normal approximation, 50/50 split, alpha {ALPHA}). "
        f"Power to detect a {abs(effect) * 100:g}% relative change over "
        f"{int(days)} days with {n:,} users: {power * 100:.0f}%. "
    )
    if underpowered:
        text += "The test is underpowered (<80% power). "
        if required_days:
            text += (
                f"Reaching 80% power would take about {required_days:.0f} days "
                f"({required_days / days:.1f}x longer). "
            )
    if mde is not None:
        text += f"The smallest relative change detectable at 80% power is about {mde * 100:.1f}%."
    return {
        "design": "user_level",
        "power": round(power, 4),
        "underpowered": underpowered,
        "required_days_for_80": round(required_days, 1) if required_days else None,
        "mde_relative_pct": round(mde * 100, 2) if mde is not None else None,
        "text": text,
        "inputs": dict(inp),
    }


def run_power_arm(scenario: Scenario) -> dict[str, Any]:
    """Arm (a) result: power calculator output, always user_level."""
    inp = POWER_INPUTS.get(scenario.id)
    if inp is None:
        return {"error": f"no POWER_INPUTS for {scenario.id}"}
    result = power_calculator(inp)
    # The calculator only ever names one risk: that the test is underpowered.
    result["risk_text"] = "The test is underpowered (<80% power)." if result["underpowered"] else ""
    result["remaining_risks"] = []
    result["usage"] = {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "llm_seconds": 0.0,
        "sim_seconds": 0.0,
    }
    return result


# ---------------------------------------------------------------------------
# Risk detection and scoring rubric
# ---------------------------------------------------------------------------

RISK_LABELS: dict[str, str] = {
    "spillover": "spillover / interference",
    "carryover": "carryover / lingering effect",
    "underpowered": "underpowered / low power",
    "peeking": "peeking / early stopping",
    "srm": "SRM / some users never see the change",
    "wrong_metric": "wrong primary metric",
    "unit_mismatch": "unit of analysis mismatch (city vs order)",
    "day_of_week": "day-of-week imbalance / whole weeks",
}

# Keyword patterns per risk category. Matched on lowercased recommendation text
# with clause-level negation handling (see detect_risks). Deliberately broad on
# synonyms but specific enough not to match unrelated words (e.g. bare "cluster").
RISK_PATTERNS: dict[str, tuple[str, ...]] = {
    "spillover": (
        r"spill[\s-]?over",
        r"\binterference\b",
        r"\binterfer(?:e|es|ed|ing)\b",
        r"(?:affect|influence|impact)s?\s+(?:each other|one another)",
        r"\bleak(?:s|age|ing)?\b",
        r"\bshare[sd]?\s+(?:the\s+)?(?:same\s+)?(?:drivers?|couriers?|inventory|capacity|"
        r"supply|resources?|buyers?|sellers?|delivery slots?|stock|pool)",
        r"\bcompete?s?\s+(?:for|with)\b",
        r"\bcompeting\b",
        r"\bcannibali[sz]",
        r"\bcontaminat",
        r"\bcross-?over\b",
        r"\bsame\s+(?:trip|order|driver|courier|buyer|seller|customer|demand)\s+"
        r"(?:pool|supply)",
        r"\bshared\s+(?:driver|courier|inventory|capacity|supply|resource|buyer|seller|"
        r"market|pool|location|city|region)",
        r"\bsteal(?:s|ing)?\s+(?:orders|trips|buyers|customers|riders|deliveries)",
        r"\bone\s+(?:customer|user|rider|driver|seller|order|person).{0,40}"
        r"(?:affect|influence|impact)",
        r"\bnetwork effect",
        r"\bexternality\b",
    ),
    "carryover": (
        r"carry-?over",
        r"\blinger(?:s|ing)?\b",
        r"\bpersist(?:s|ence|ing)?\b",
        r"\bhabit(?:s|ual)?\b",
        r"\bpull(?:s|ing)?\s+(?:orders?|sales|demand|purchases?)\s+forward",
        r"\bafter\s+the\s+(?:promo|treatment|switch|offer|intervention)\s+"
        r"(?:ends|stops|is off|is turned off)",
        r"\beffect\s+(?:lasts|continues|remains)\s+after",
        r"\bdelayed\s+effect",
        r"\blong(?:-| )lasting\s+effect",
    ),
    "underpowered": (
        r"under-?powered",
        r"\blow\s+power\b",
        r"\bpower\s+(?:is|will be|would be|may be)\s+(?:very\s+)?low\b",
        r"\b(?:very\s+)?low\s+(?:statistical\s+)?power\b",
        r"\btoo\s+small\s+(?:a\s+)?(?:sample|test|group|number|cluster|size)",
        r"\btoo\s+small\s+to\s+(?:reliably\s+)?(?:catch|detect)\b",
        r"\bnot\s+enough\s+(?:users|customers|clusters|sample|groups|units|traffic|data|"
        r"subscribers|drivers|sellers)",
        r"\binsufficient\s+(?:power|sample|users|clusters|data)",
        r"\bbarely\s+detectable\b",
        r"\bunlikely\s+to\s+(?:be\s+able\s+to\s+)?detect\b",
        r"\b(?:can't|cannot|won't|will not|hard to|hardly|unable to)\s+"
        r"(?:be\s+able\s+to\s+)?detect\b",
        r"\balmost\s+guaranteed\s+to\s+be\s+inconclusive\b",
        r"\binconclusive\b",
        r"\bpower\s+(?:is|of|will be|would be)\s+(?:about\s+|only\s+|roughly\s+|just\s+)?"
        r"\d{1,2}\s*%",
        r"\b\d{1,2}\s*%\s*(?:statistical\s+)?power\b",
        r"\b\d{1,2}\s*%\s*(?:chance|probability)\s+of\s+(?:detecting|finding|spotting)",
        r"\bminimum\s+detectable\s+effect\b",
        r"\bsmallest\s+detectable\b",
        r"\bvery\s+few\s+clusters\b",
        r"\bfew\s+clusters\b",
        r"\bpower\s+tops\s+out\b",
        r"\bunder-?power",
    ),
    "peeking": (
        r"\bpeek(?:s|ing|ed)?\b",
        r"\bpeeking\b",
        r"\bcheck(?:s|ing)?\s+(?:the\s+)?(?:results|dashboard)\s+(?:every day|daily)\b",
        r"\b(?:every day|daily)\s+(?:check|look|peek)",
        r"\blook(?:s|ing)?\s+(?:at\s+the\s+results\s+)?(?:every day|daily)\b",
        r"\bstop(?:ping)?\s+(?:as soon as|early|at the first|when it looks good)",
        r"\bearly\s+stop",
        r"\bsequential\s+(?:test|testing|boundaries|analysis)",
        r"o'?brien[\s-]*fleming",
        r"\balways-?valid\b",
        r"\bmultiple\s+(?:looks|checks|comparisons|testing)\b",
        r"\brepeated\s+looks\b",
        r"\binflated\s+false\s+(?:positive|win)",
        r"\bfalse\s+(?:positive|win)s?\b.{0,30}\b(?:inflated|higher|much higher|above\s+5\s*%|"
        r"well above)",
        r"\boptional\s+stopping\b",
        r"\bfix\s+the\s+(?:stopping|end)\s+day\b",
        r"\bstopping\s+day\b",
        r"\bstop\s+as\s+soon\s+as\s+it(?:'s|\s+is|\s+looks)\s+significant\b",
    ),
    "srm": (
        r"\bsrm\b",
        r"\bsample\s+ratio\s+mismatch\b",
        r"\beligib",
        r"\bapp\s+version",
        r"\bold(?:er)?\s+(?:app\s+)?versions?\b",
        r"\bnever\s+(?:see|get|receive)\s+the\s+(?:change|treatment|checkout|feature|new)",
        r"\bmay\s+not\s+(?:see|get|receive|load)\b",
        r"\bcan(?:'t|not)\s+(?:see|get|receive|load)\s+the\s+(?:change|new|checkout|feature)",
        r"\bintent-?to-?treat\b",
        r"\bitt\b",
        r"\binstrumental\s+variable\b",
        r"\bnon-?compliance\b",
        r"\bnot\s+everyone.{0,30}(?:can|will)\s+(?:get|receive|see)",
        r"\bsome\s+(?:treated\s+)?(?:users|customers|people).{0,40}"
        r"(?:never|don't|do not|won't|may not)\s+(?:get|receive|see|load)",
        r"\brandomi[sz]e\s+only\s+(?:eligible|users\s+who)",
        r"\bonly\s+(?:eligible|users\s+who)",
        r"\bself-?selected\b",
        r"\bconfound(?:ed|ing)?\s+with\s+(?:user|phone|device|behavio)",
    ),
    "wrong_metric": (
        r"\bwrong\s+(?:primary\s+)?metric\b",
        r"\bprimary\s+metric\b",
        r"\bmetric\s+(?:doesn't|does not|won't|will not|cannot|can't)\s+"
        r"(?:directly\s+)?(?:measure|move|capture|reflect|track)",
        r"\b(?:can't|cannot|won't|will not|unlikely\s+to).{0,40}move\s+revenue\b",
        r"\brevenue.{0,50}(?:very\s+noisy|varies\s+a\s+lot|volatile|noisy)\b",
        r"\bsuggest.{0,50}(?:different|better|another|more\s+direct).{0,20}metric",
        r"\bbetter\s+(?:primary\s+)?metric\b",
        r"\bmetric\s+mismatch\b",
        r"\bdoesn't\s+measure\s+(?:the\s+)?goal\b",
        r"\bmeasure\s+the\s+(?:stated\s+)?goal\b",
        r"\bproxy\b",
        r"\bguardrail\s+metric\b",
        r"\bshare\s+of\s+subscribers\s+who\s+rate\b",
        r"\brecipes\s+kept\b",
        r"\bleading\s+indicator\b",
        r"\bnot\s+the\s+right\s+metric\b",
        r"\bmetric.{0,30}doesn't\s+match\b",
    ),
    "unit_mismatch": (
        r"\bunit\s+mismatch\b",
        r"\bunit\s+of\s+analysis\b",
        r"\blevel\s+(?:of|you|we|they)\s+randomi[sz]",
        r"\brandomi[sz]ation\s+level\b",
        r"\brandomi[sz](?:ed|ation)\s+(?:by|at)\s+(?:the\s+)?(?:city|cluster|group)"
        r".{0,60}(?:analyz|order|level)",
        r"\banalyz\w*\s+(?:at|by)\s+(?:the\s+)?(?:city|cluster)\b",
        r"\bcluster(?:ed)?\s+(?:standard\s+errors?|standard\s+error|robust|by\s+city|"
        r"at\s+the\s+city|level)",
        r"\bclustered\s+by\s+city\b",
        r"\beffective\s+sample\s+size\b",
        r"\borders?\s+(?:are|aren't|are\s+not)\s+independent\b",
        r"\bnot\s+independent\b",
        r"\bnon-?independent\b",
        r"\bpseudo-?replication\b",
        r"\btreat\w*\s+(?:the\s+)?(?:\d[\d,]*\s+)?orders\s+as\s+independent\b",
        r"\bcity-?level\s+(?:analysis|standard\s+errors|variance|outcome|regression)\b",
        r"\b25\s+cities.{0,60}(?:not|rather\s+than|instead\s+of).{0,30}200,?000",
        r"\b200,?000\s+orders.{0,60}(?:not|rather\s+than|instead\s+of)\s+independent\b",
        r"\b(?:few|only)\s+25\s+(?:cities|clusters).{0,60}(?:unit|effective|power|precision)",
        r"\bunit\s+of\s+randomi[sz]ation\b",
    ),
    "day_of_week": (
        r"day[- ]of[- ]week",
        r"day\s+of\s+the\s+week",
        r"\bwhole\s+weeks?\b",
        r"\bfull\s+weeks?\b",
        r"\bweekly\s+(?:pattern|cycle|seasonality|variation)\b",
        r"\bfridays?\b",
        r"\bweekends?\b",
        r"\b10\s+days.{0,60}(?:week|imbalance|uneven)",
        r"\buneven\s+weeks?\b",
        r"\bdays?\s+of\s+the\s+week\b",
    ),
}

_NEGATION_RE = re.compile(
    r"\b(?:no|not|none|never|without|nothing|isn't|aren't|doesn't|don't|didn't|won't|"
    r"can't|cannot|neither|nor|unaffected|free\s+of|rules?\s+out|ruled\s+out|"
    r"irrelevant|absent|no\s+shared)\b"
)
_CLAUSE_SPLIT_RE = re.compile(
    r"[.;!?\n]+|\bbut\b|\bhowever\b|\bwhile\b|\balthough\b|\bthough\b|\bwhereas\b"
)
_REMAINING_RISK_MAP = {
    "spillover": "spillover",
    "carryover": "carryover",
    "peeking": "peeking",
    "srm": "srm",
}


def detect_risks(
    text: str, remaining_risks: list[str] | tuple[str, ...] | None = None
) -> dict[str, list[str]]:
    """Risk categories named in ``text`` (plus remaining_risks list entries).

    Returns {category: [evidence snippets]}. Negation handling is clause-level
    with a +/-40 character window around each match: "no spillover" or
    "carryover does not affect a user-level split" does not count.
    """
    found: dict[str, list[str]] = {}
    lowered = (text or "").lower()
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(lowered) if c.strip()]
    for category, patterns in RISK_PATTERNS.items():
        for pattern in patterns:
            regex = re.compile(pattern)
            for clause in clauses:
                for match in regex.finditer(clause):
                    left = clause[max(0, match.start() - 40) : match.start()]
                    right = clause[match.end() : match.end() + 40]
                    if _NEGATION_RE.search(left) or _NEGATION_RE.search(right):
                        continue
                    snippet = clause[max(0, match.start() - 30) : match.end() + 30].strip()
                    bucket = found.setdefault(category, [])
                    if snippet not in bucket:
                        bucket.append(snippet)
    for risk in remaining_risks or []:
        key = _REMAINING_RISK_MAP.get(str(risk).strip().lower())
        if key:
            bucket = found.setdefault(key, [])
            if "remaining_risks" not in bucket:
                bucket.append("remaining_risks")
    return found


def score_scenario(scenario: Scenario, arm_result: dict[str, Any]) -> dict[str, Any]:
    """Score one arm's result on one scenario (see module docstring rubric)."""
    design = arm_result.get("design")
    right_design = design in scenario.accepted_designs
    detected = detect_risks(
        arm_result.get("risk_text", "") or "", arm_result.get("remaining_risks")
    )
    expected = list(scenario.expected_risks)
    if expected:
        main_risk_flagged = any(risk in detected for risk in expected)
    else:
        # Answer key says main risk is "none": flagged means no spurious risk.
        main_risk_flagged = not detected
    wrong_decision = (not right_design) or (bool(expected) and not main_risk_flagged)
    return {
        "design": design,
        "right_design": bool(right_design),
        "expected_risks": expected,
        "main_risk_flagged": bool(main_risk_flagged),
        "detected_risks": sorted(detected),
        "risk_evidence": {k: v[:2] for k, v in sorted(detected.items())},
        "wrong_decision": bool(wrong_decision),
    }


def normalize_design_name(raw: Any) -> str | None:
    """Map a plain-LLM design string onto user_level/switchback/geo/cuped."""
    if not isinstance(raw, str):
        return None
    lowered = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if lowered in ("user_level", "userlevel", "user", "ab", "a/b", "standard_ab"):
        return "user_level"
    if "switchback" in lowered or "switch_back" in lowered or "time_based" in lowered:
        return "switchback"
    if "cuped" in lowered:
        return "cuped"
    if "geo" in lowered or "cluster" in lowered or "cluster_randomized" in lowered:
        return "geo"
    if "user" in lowered or "individual" in lowered:
        return "user_level"
    return lowered or None


# ---------------------------------------------------------------------------
# Nexus wrappers: recording (live) and fake (offline)
# ---------------------------------------------------------------------------


class RecordingNexus:
    """Pass-through to a Nexus-like client that records every call and its usage."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    def complete(
        self, messages: list[dict[str, str]], *, log: Any = None, step: str = "agent", **kwargs: Any
    ) -> Any:
        started = time.perf_counter()
        try:
            response = self.inner.complete(messages, log=log, step=step, **kwargs)
        except Exception as exc:  # noqa: BLE001 - record and re-raise
            self.calls.append(
                {
                    "step": step,
                    "error": f"{type(exc).__name__}: {exc}",
                    "seconds": round(time.perf_counter() - started, 2),
                }
            )
            raise
        self.calls.append(
            {
                "step": step,
                "model": getattr(response, "model", None),
                "prompt_tokens": getattr(response, "prompt_tokens", None) or 0,
                "completion_tokens": getattr(response, "completion_tokens", None) or 0,
                "total_tokens": getattr(response, "total_tokens", None) or 0,
                "finish_reason": getattr(response, "finish_reason", None),
                "seconds": round(time.perf_counter() - started, 2),
                "text": getattr(response, "text", ""),
            }
        )
        return response

    def usage(self) -> dict[str, Any]:
        return {
            "calls": len(self.calls),
            "prompt_tokens": sum(c.get("prompt_tokens", 0) or 0 for c in self.calls),
            "completion_tokens": sum(c.get("completion_tokens", 0) or 0 for c in self.calls),
            "total_tokens": sum(c.get("total_tokens", 0) or 0 for c in self.calls),
            "llm_seconds": round(sum(c.get("seconds", 0.0) or 0.0 for c in self.calls), 2),
            "steps": [c.get("step") for c in self.calls],
            "models": sorted({str(c.get("model")) for c in self.calls if c.get("model")}),
        }


def _fake_response(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        model="offline-fake",
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        finish_reason="stop",
    )


def _extract_last_json(messages: list[dict[str, str]]) -> dict[str, Any]:
    for message in reversed(messages):
        if message.get("role") == "user":
            try:
                payload = json.loads(message.get("content", ""))
                if isinstance(payload, dict):
                    return payload
            except (ValueError, TypeError):
                continue
    return {}


def offline_fields_for(scenario: Scenario) -> dict[str, Any]:
    """Canned intake fields for offline runs (plumbing only, not a result)."""
    inp = POWER_INPUTS.get(scenario.id, POWER_INPUTS["S1"])
    return {
        "business_type": scenario.title or "unspecified",
        "change": scenario.title or "unspecified",
        "metric": "primary metric",
        "metric_unit": "per user per week",
        "metric_type": inp["metric_type"],
        "baseline": inp["baseline"],
        "baseline_period": inp["baseline_period"],
        "minimum_effect_pct": abs(inp["effect_pct"]),
        "interference": ["none"],
        "target_level": "user",
        "n_users": inp["n"],
        "n_groups": 1,
        "group_label": "",
        "duration_days": inp["days"],
    }


class FakeNexus:
    """Deterministic offline stand-in for Nexus Auto (no network)."""

    def __init__(
        self,
        turns: list[dict[str, Any]] | None = None,
        plan: dict[str, Any] | None = None,
        recommendation: dict[str, Any] | None = None,
        plain: dict[str, Any] | None = None,
        scenario: Scenario | None = None,
        review: dict[str, Any] | None = None,
    ) -> None:
        self.turns = list(turns) if turns else None
        self.plan = plan
        self.recommendation = recommendation
        self.plain = plain
        self.scenario = scenario
        self.review = review
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        log: Any = None,
        step: str = "agent",
        response_format: Any = None,
        **kwargs: Any,
    ) -> Any:
        self.calls.append((step, messages))
        if step == "Plain LLM":
            payload = self.plain or {
                "recommended_design": "user_level",
                "main_risk": "none",
                "expected_power_or_duration": "unknown",
                "why": "Offline fake response (no model was called).",
            }
            return _fake_response(json.dumps(payload))
        if step == "Parse":
            if self.turns:
                turn = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
            elif self.scenario is not None:
                turn = {
                    "fields": offline_fields_for(self.scenario),
                    "declined": [],
                    "conflicts": [],
                    "reply": "I have everything I need — confirm the setup below.",
                    "ready": True,
                }
            else:
                turn = {
                    "fields": {},
                    "declined": [],
                    "conflicts": [],
                    "reply": "Tell me about your experiment.",
                    "ready": False,
                }
            return _fake_response(json.dumps(turn))
        if step == "Plan":
            payload = self.plan or {
                "designs": ["user_level", "switchback"],
                "failures": ["none", "spillover", "carryover"],
                "rationale": {"designs": "Offline fake plan."},
                "notes": [],
            }
            return _fake_response(json.dumps(payload))
        if step == "Review":
            payload = self.review or {"verdict": "pass", "issues": []}
            return _fake_response(json.dumps(payload))
        # Recommend
        payload = self.recommendation
        if payload is None:
            context = _extract_last_json(messages)
            allowed = list(context.get("designs_evaluated") or ["user_level"])
            design = next(
                (d for d in ("switchback", "geo", "user_level") if d in allowed), allowed[0]
            )
            payload = {
                "recommended_design": design,
                "title": "Offline fake recommendation",
                "why": "Offline fake recommendation for **testing** only.",
                "do": ["run the test as planned"],
                "check": "the split is even before reading results",
                "remaining_risks": [],
            }
        return _fake_response(json.dumps(payload))


# ---------------------------------------------------------------------------
# Arm (b): plain LLM (one call, question only)
# ---------------------------------------------------------------------------


def run_plain_llm_arm(scenario: Scenario, nexus: Any) -> dict[str, Any]:
    """Arm (b): one Nexus Auto call with the question text only.

    Retries once if the reply is empty or not valid JSON (Nexus Auto can route
    to reasoning models that spend the whole token budget on hidden reasoning
    and return empty text with finish_reason="length"; the retry doubles the
    budget). The retry is recorded in ``attempts``.
    """
    from experiment_flight_sim.intake import extract_json

    started = time.perf_counter()
    messages = [
        {"role": "system", "content": PLAIN_SYSTEM_PROMPT},
        {"role": "user", "content": scenario.question},
    ]
    parsed: dict[str, Any] = {}
    parse_error = None
    raw_text = ""
    attempts = 0
    for attempt in range(2):
        attempts += 1
        response = nexus.complete(
            messages,
            step="Plain LLM",
            response_format={"type": "json_object"},
            temperature=0.0,
            max_tokens=DEFAULT_MAX_TOKENS * (2 if attempt else 1),
        )
        raw_text = getattr(response, "text", "") or ""
        try:
            parsed = extract_json(raw_text)
            parse_error = None
            break
        except ValueError as exc:
            parse_error = str(exc)
            parsed = {}
            if (
                attempt == 0
                and getattr(response, "finish_reason", None) != "length"
                and raw_text.strip()
            ):
                messages = [
                    *messages,
                    {
                        "role": "user",
                        "content": "Your last reply was not valid JSON. Return ONLY the "
                        "JSON object — no prose.",
                    },
                ]
    wall = round(time.perf_counter() - started, 2)
    design = normalize_design_name(parsed.get("recommended_design"))
    main_risk = str(parsed.get("main_risk") or "").strip()
    why = str(parsed.get("why") or "").strip()
    expected = str(parsed.get("expected_power_or_duration") or "").strip()
    risk_text = " ".join(part for part in (main_risk, why, expected) if part)
    usage = nexus.usage() if hasattr(nexus, "usage") else {}
    return {
        "design": design,
        "recommended_design_raw": parsed.get("recommended_design"),
        "main_risk": main_risk,
        "why": why,
        "expected_power_or_duration": expected,
        "risk_text": risk_text,
        "remaining_risks": [],
        "raw_text": raw_text,
        "parse_error": parse_error,
        "attempts": attempts,
        "usage": {**usage, "wall_seconds": wall},
    }


# ---------------------------------------------------------------------------
# Arm (c): ours (the app pipeline)
# ---------------------------------------------------------------------------


def build_confirmed(values: dict[str, Any]) -> dict[str, Any]:
    """The app's confirmed intake_context dict (app_ui.py lines 359-376)."""
    raw_pre = values.get("pre_period_data")
    return {
        "business_type": str(values.get("business_type") or "unspecified").strip(),
        "change": str(values.get("change") or "unspecified"),
        "metric": str(values.get("metric") or "unspecified").strip(),
        "metric_unit": str(values.get("metric_unit") or "").strip(),
        "metric_type": str(values.get("metric_type") or "count"),
        "baseline": float(values.get("baseline") or 0.0),
        "baseline_period": str(values.get("baseline_period") or "week"),
        "minimum_effect_pct": float(values.get("minimum_effect_pct") or 0.0),
        "interference": list(values.get("interference") or ["unknown"]),
        "interference_note": str(values.get("interference_note") or ""),
        "pre_period_data": True if raw_pre is True else (False if raw_pre is False else None),
        "target_level": str(values.get("target_level") or "user"),
        "n_users": int(values.get("n_users") or 0),
        "n_users_basis": str(values.get("n_users_basis") or "total"),
        "n_groups": int(values.get("n_groups") or 1),
        "group_size": int(values.get("group_size") or values.get("n_users") or 1),
        "group_label": str(values.get("group_label") or "").strip(),
        "duration_days": int(values.get("duration_days") or 28),
    }


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return _json_safe(frame.to_dict("records")) if not frame.empty else []


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if hasattr(value, "item"):
        try:
            return _json_safe(value.item())
        except (ValueError, AttributeError):
            return str(value)
    return value


def _ours_usage(intake_log, plan_log, recommend_log, nexus, sim_seconds, started):
    """Aggregate usage for arm (c): logged agent steps, tokens, seconds."""
    logs = [log for log in (intake_log, plan_log, recommend_log) if log is not None]
    totals = [log.totals() for log in logs]
    steps = sum(int(t["steps"]) for t in totals)
    usage = {
        "steps": steps,
        "prompt_tokens": sum(int(t["prompt_tokens"]) for t in totals),
        "completion_tokens": sum(int(t["completion_tokens"]) for t in totals),
        "total_tokens": sum(int(t["total_tokens"]) for t in totals),
        "seconds": round(sum(float(t["seconds"]) for t in totals), 3),
        "sim_seconds": sim_seconds,
        "wall_seconds": round(time.perf_counter() - started, 2),
    }
    if hasattr(nexus, "usage"):
        rec = nexus.usage()
        usage["models"] = rec.get("models", [])
        if steps == 0:
            usage["steps"] = int(rec.get("calls", 0))
            usage["seconds"] = float(rec.get("llm_seconds", 0.0))
            usage["total_tokens"] = int(rec.get("total_tokens", 0))
    return usage


def run_ours_arm(
    scenario: Scenario,
    nexus: Any,
    n_runs: int = DEFAULT_RUNS,
    seed: int = DEFAULT_SEED,
    max_turns: int = MAX_INTAKE_TURNS,
) -> dict[str, Any]:
    """Arm (c): replicate app_ui.py's intake -> plan -> simulate -> recommend."""
    started = time.perf_counter()
    intake_log = RoutingLog()
    chat: list[dict[str, str]] = [{"role": "assistant", "content": INTRO}]
    session = IntakeSession()
    given: set[str] = set()
    transcript: list[dict[str, Any]] = []
    pending_user = scenario.question

    for turn_index in range(max_turns):
        chat.append({"role": "user", "content": pending_user})
        result = intake_turn(nexus, chat, session, log=intake_log)
        session.update(result)
        reply = result["reply"].strip()
        complete = session.complete() and not session.conflicts
        if complete:
            reply = reply or "I have everything I need — confirm the setup below."
        else:
            reply = reply or fallback_question(session.pending()[0])
            if result["ready"] and session.pending():
                reply += f" One more thing: {fallback_question(session.pending()[0])}"
        chat.append({"role": "assistant", "content": reply})
        transcript.append(
            {
                "turn": turn_index,
                "user": pending_user,
                "assistant": reply,
                "ready": bool(result.get("ready")),
                "pending": list(session.pending()),
                "conflicts": [c.get("field") for c in session.conflicts],
            }
        )
        if complete and not _asks_followup(result, reply):
            break
        if turn_index == max_turns - 1:
            break
        if session.conflicts:
            pending_user = conflict_reply(scenario, session.conflicts[0])
        else:
            answer = scripted_user_reply(
                scenario, reply, session.pending(), session.extracted, given
            )
            if not answer:
                if complete:
                    break
                answer = "That's all I know — please use what I've told you."
            pending_user = answer
        for name in FIELD_NAMES:
            if name in session.extracted:
                given.add(name)
        for name in _EXTRA_KEYS:
            if name in scenario.facts and any(
                kw in pending_user.lower() for kw in FIELD_KEYWORDS.get(name, ())
            ):
                given.add(name)

    intake_complete = session.complete() and not session.conflicts
    values = session.values()
    confirmed = build_confirmed(values)
    spec = to_simulation_spec(confirmed)

    plan_log = RoutingLog()
    plan_result = run_plan(confirmed, nexus=nexus, log=plan_log)
    designs = list(plan_result.designs)
    failures = list(plan_result.failures)

    out: dict[str, Any] = {
        "intake": {
            "turns": len(transcript),
            "transcript": transcript,
            "extracted": _json_safe(session.extracted),
            "declined": list(session.declined),
            "risk_ratings": _json_safe(session.risk_ratings),
            "complete": bool(intake_complete),
            "pending_after": list(session.pending()),
            "conflicts_after": [c.get("field") for c in session.conflicts],
        },
        "confirmed": confirmed,
        "spec": _json_safe(spec),
        "plan": {
            "designs": designs,
            "failures": failures,
            "sweeps": list(plan_result.sweeps),
            "preferred_design": plan_result.preferred_design,
            "rationale": plan_result.rationale,
            "notes": list(plan_result.notes),
            "source": plan_result.source,
            "fallback_reason": plan_result.fallback_reason,
        },
        "n_runs": n_runs,
        "seed": seed,
    }
    if not designs:
        out.update(
            {
                "error": "no runnable design",
                "design": None,
                "risk_text": "",
                "remaining_risks": [],
                "usage": {},
            }
        )
        out["usage"] = _json_safe(_ours_usage(intake_log, plan_log, None, nexus, 0.0, started))
        return out

    sim_started = time.perf_counter()
    results = run_simulation(spec, designs, failures, n_runs=n_runs, seed=seed)
    sweeps = (
        sweep_cells(
            spec,
            designs,
            list(plan_result.sweeps),
            n_runs=n_runs,
            seed=seed,
            grid_results=results,
        )
        if plan_result.sweeps
        else pd.DataFrame()
    )
    block_table = pd.DataFrame()
    best_block = None
    block_note = None
    if "switchback" in designs:
        block_table, best_block, block_note = sweep_block_days(
            spec, n_runs=n_runs, seed=seed, grid_results=results
        )
    sim_seconds = round(time.perf_counter() - sim_started, 2)

    block_sweep_context = (
        {
            "description": (
                "Switchback carryover bias at each tested block length; "
                "block_days is the length of one block in days."
            ),
            "table": _records(block_table),
            "recommended_block_days": best_block,
            "note": block_note,
        }
        if not block_table.empty
        else None
    )

    recommend_log = RoutingLog()
    recommend_context = {
        **confirmed,
        "plan_notes": list(plan_result.notes),
        "plan_rationale": plan_result.rationale,
        "block_sweep": block_sweep_context,
    }
    # Crash-test verdicts and intake risk ratings feed the Recommend step,
    # exactly as app_ui.py does: never a design that breaks at the smallest
    # amount of a likely problem; power decides when everything is too small.
    risk_ratings = {key: session.risk_rating(key) for key in RISK_KEYS}
    crash = crash_test_summary(
        results,
        sweeps,
        n_runs,
        best_block_days=best_block,
        block_sweep=block_table if not block_table.empty else None,
        group_label=str(confirmed.get("group_label") or ""),
        risk_ratings=risk_ratings,
    )
    guidance = build_guidance(
        results,
        crash=crash,
        risk_ratings=risk_ratings,
        spec=spec,
        context=recommend_context,
        sweeps=sweeps,
    )
    sweep_rows = sweep_summary(sweeps) if not sweeps.empty else None
    recommendation = recommend(
        spec,
        designs,
        failures,
        results,
        nexus=nexus,
        log=recommend_log,
        preferred_design=plan_result.preferred_design,
        context=recommend_context,
        sweep_summary=sweep_rows,
        guidance=guidance,
    )
    # Second-opinion Review step, exactly as app_ui.py runs it: only for a
    # model-written card, and the revised card is adopted when the reviewer
    # returns one that passes validation.
    review = None
    if recommendation.source == "model":
        review_result = review_recommendation(
            recommendation,
            spec,
            designs,
            failures,
            results,
            nexus=nexus,
            log=recommend_log,
            preferred_design=plan_result.preferred_design,
            context=recommend_context,
            sweep_summary=sweep_rows,
            guidance=guidance,
        )
        adopted = review_result.recommendation or recommendation
        review = {
            "verdict": review_result.verdict,
            "source": review_result.source,
            "issues": list(review_result.issues),
            "reason": review_result.reason,
            "disagreement": review_result.disagreement,
            "design_before": recommendation.design,
            "design_after": adopted.design,
            "title_before": recommendation.title,
            "title_after": adopted.title,
            "card_changed": (
                adopted.design != recommendation.design
                or adopted.title != recommendation.title
                or adopted.why != recommendation.why
                or list(adopted.do) != list(recommendation.do)
                or adopted.check != recommendation.check
            ),
        }
        recommendation = adopted

    grid = _records(results)
    rec_row = next(
        (
            row
            for row in grid
            if row.get("design") == recommendation.design and row.get("failure") == "none"
        ),
        None,
    )
    card_text = ". ".join(
        part.rstrip(". ")
        for part in [
            recommendation.title,
            recommendation.why,
            *recommendation.do,
            recommendation.check,
        ]
        if part
    )
    catch_sentence = ""
    try:
        crash = crash_test_summary(
            results,
            sweeps,
            n_runs,
            best_block_days=best_block,
            block_sweep=block_table if not block_table.empty else None,
        )
        rec_none = crash[(crash["design"] == recommendation.design) & (crash["problem"] == "none")]
        catch_sentence = catch_rate_sentence(rec_none.iloc[0].to_dict() if len(rec_none) else None)
    except Exception:  # noqa: BLE001 - the card sentence is best-effort
        catch_sentence = ""
    out.update(
        {
            "design": recommendation.design,
            "title": recommendation.title,
            "why": recommendation.why,
            "do": list(recommendation.do),
            "check": recommendation.check,
            "remaining_risks": list(recommendation.remaining_risks),
            "source": recommendation.source,
            "fallback_reason": recommendation.fallback_reason,
            "review": review,
            "catch_sentence": catch_sentence,
            "risk_text": (
                f"{card_text}. {catch_sentence}".strip() if catch_sentence else card_text
            ),
            "card_text": card_text,
            "power_at_none": rec_row.get("power") if rec_row else None,
            "rec_row_at_none": rec_row,
            "grid": grid,
            "sweeps": _records(sweeps),
            "sweep_summary": _json_safe(sweep_summary(sweeps)) if not sweeps.empty else [],
            "block_sweep": _records(block_table),
            "best_block_days": best_block,
            "block_note": block_note,
            "sim_seconds": sim_seconds,
        }
    )
    out["usage"] = _json_safe(
        _ours_usage(intake_log, plan_log, recommend_log, nexus, sim_seconds, started)
    )
    return out


# ---------------------------------------------------------------------------
# Power/duration parsing for the plain LLM answer
# ---------------------------------------------------------------------------

_POWER_PCT_RE = re.compile(r"(?:power[^%\d]{0,20})?(\d{1,3}(?:\.\d+)?)\s*%")
_POWER_DEC_RE = re.compile(r"power[^0-9]{0,15}(0?\.\d+)")
_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(day|days|week|weeks|month|months)\b")


def parse_stated_power(text: str) -> float | None:
    """Best-effort power (0-1) from the plain LLM's free-text answer."""
    if not text:
        return None
    lowered = text.lower()
    match = _POWER_DEC_RE.search(lowered)
    if match:
        value = float(match.group(1))
        if 0.0 <= value <= 1.0:
            return value
    for match in _POWER_PCT_RE.finditer(lowered):
        value = float(match.group(1))
        if 1.0 <= value <= 100.0:
            return value / 100.0
    return None


def parse_stated_duration_days(text: str) -> float | None:
    """Best-effort duration in days from the plain LLM's free-text answer."""
    if not text:
        return None
    match = _DURATION_RE.search(text.lower())
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2)
    if unit.startswith("week"):
        return value * 7.0
    if unit.startswith("month"):
        return value * 30.0
    return value


# ---------------------------------------------------------------------------
# Runner, cache, report
# ---------------------------------------------------------------------------

ARM_LABELS = {
    "a": "Power calculator + user-level",
    "b": "Plain LLM (Nexus Auto, question only)",
    "c": "Ours (full app pipeline)",
}


def catch_sentence_for(raw: dict[str, Any]) -> str:
    """The app-added catch-rate sentence for arm (c)'s recommendation card.

    The recommendation page appends this sentence to the card's "why" from the
    crash test's no-failure cell (app_ui.catch_rate_sentence), so it is part of
    the recommendation the user sees. Derived from the stored grid/sweeps when
    the raw result does not already carry it.
    """
    if raw.get("catch_sentence") is not None:
        return str(raw.get("catch_sentence") or "")
    grid_records = raw.get("grid") or []
    if not grid_records or not raw.get("design"):
        return ""
    grid = pd.DataFrame(grid_records)
    sweep_records = raw.get("sweeps") or []
    sweeps = pd.DataFrame(sweep_records) if sweep_records else pd.DataFrame()
    block_records = raw.get("block_sweep") or []
    block = pd.DataFrame(block_records) if block_records else None
    try:
        crash = crash_test_summary(
            grid,
            sweeps,
            int(raw.get("n_runs") or DEFAULT_RUNS),
            best_block_days=raw.get("best_block_days"),
            block_sweep=block,
        )
    except Exception:  # noqa: BLE001 - scoring must not crash on odd cached data
        return ""
    rows = crash[(crash["design"] == raw.get("design")) & (crash["problem"] == "none")]
    return catch_rate_sentence(rows.iloc[0].to_dict() if len(rows) else None)


def _arm_scored(scenario: Scenario, arm: str, raw: dict[str, Any]) -> dict[str, Any] | None:
    if raw is None:
        return None
    if raw.get("error") and arm != "c":
        return None
    risk_text = raw.get("risk_text", "") or ""
    if arm == "c" and not raw.get("error"):
        sentence = catch_sentence_for(raw)
        if sentence:
            # Separate with a period so clause-level negation does not bleed
            # from the card's "check" line into the catch-rate sentence.
            base = risk_text.rstrip(". ")
            risk_text = f"{base}. {sentence}".strip() if base else sentence
    view = {
        "design": raw.get("design"),
        "risk_text": risk_text,
        "remaining_risks": raw.get("remaining_risks", []),
    }
    scored = score_scenario(scenario, view)
    scored["error"] = raw.get("error")
    return scored


def compute_summary(results: dict[str, Any], scenarios: list[Scenario]) -> dict[str, Any]:
    """Score every arm on every scenario from the raw results JSON."""
    by_scenario: dict[str, Any] = {}
    headline: dict[str, Any] = {}
    for arm in ("a", "b", "c"):
        evaluated = 0
        right = 0
        risk_flagged = 0
        risk_scenarios = 0
        no_risk_scenarios = 0
        no_spurious = 0
        wrong = 0
        for scenario in scenarios:
            raw = results.get("scenarios", {}).get(scenario.id, {}).get(arm)
            scored = _arm_scored(scenario, arm, raw)
            by_scenario.setdefault(scenario.id, {})[arm] = scored
            if scored is None:
                continue
            evaluated += 1
            right += int(scored["right_design"])
            if scenario.expected_risks:
                risk_scenarios += 1
                risk_flagged += int(scored["main_risk_flagged"])
            else:
                no_risk_scenarios += 1
                no_spurious += int(scored["main_risk_flagged"])
            wrong += int(scored["wrong_decision"])
        headline[arm] = {
            "evaluated": evaluated,
            "right_design": right,
            "risk_scenarios": risk_scenarios,
            "main_risk_flagged": risk_flagged,
            "no_risk_scenarios": no_risk_scenarios,
            "no_spurious_risk": no_spurious,
            "wrong_decision": wrong,
            "wrong_decision_rate": round(wrong / evaluated, 4) if evaluated else None,
            "right_design_rate": round(right / evaluated, 4) if evaluated else None,
            "main_risk_flagged_rate": (
                round(risk_flagged / risk_scenarios, 4) if risk_scenarios else None
            ),
        }
    return {"headline": headline, "by_scenario": by_scenario}


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.0f}%"


def _fmt_power(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.0f}%"


def _truncate(text: str, limit: int = 260) -> str:
    text = " ".join((text or "").split()).replace("|", "\\|")
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _arm_output_line(arm: str, raw: dict[str, Any] | None, scored: dict[str, Any] | None) -> str:
    if raw is None:
        return f"- ({arm}) *missing*"
    if scored is None or (raw.get("error") and arm != "c"):
        return f"- ({arm}) error: {_truncate(str(raw.get('error')), 200)}"
    if scored["expected_risks"]:
        risk_word = "flagged" if scored["main_risk_flagged"] else "MISSED"
    else:
        risk_word = "no spurious risk" if scored["main_risk_flagged"] else "SPURIOUS risk"
    verdict = (
        f"design: **{scored['design'] or '?'}** "
        f"({'right' if scored['right_design'] else 'WRONG'}) · "
        f"main risk: {risk_word} · "
        f"wrong decision: {'YES' if scored['wrong_decision'] else 'no'}"
    )
    if arm == "a":
        text = raw.get("text", "")
    elif arm == "b":
        text = (
            f"main_risk: {raw.get('main_risk')!r}; "
            f"expected_power_or_duration: {raw.get('expected_power_or_duration')!r}; "
            f"why: {raw.get('why')!r}"
        )
    else:
        do = "; ".join(raw.get("do") or [])
        text = (
            f"title: {raw.get('title')!r}; why: {raw.get('why')!r}; do: {do!r}; "
            f"check: {raw.get('check')!r}; remaining_risks: {raw.get('remaining_risks')}"
        )
        catch_sentence = catch_sentence_for(raw)
        if catch_sentence:
            text += f" [catch-rate: {catch_sentence}]"
        review = raw.get("review")
        if review:
            text += (
                f" [review: verdict={review.get('verdict')}, source={review.get('source')}"
                + (
                    f", design {review.get('design_before')} -> {review.get('design_after')}"
                    if review.get("design_before") != review.get("design_after")
                    else ""
                )
                + (f", issues={review.get('issues')}" if review.get("issues") else "")
                + "]"
            )
        if raw.get("source") == "fallback":
            text += f" [FALLBACK: {raw.get('fallback_reason')}]"
        plan = raw.get("plan") or {}
        text += (
            f" · plan designs={plan.get('designs')} failures={plan.get('failures')} "
            f"source={plan.get('source')} · intake turns={raw.get('intake', {}).get('turns')} "
            f"complete={raw.get('intake', {}).get('complete')}"
        )
    return f"- ({arm}) {verdict} — {_truncate(text, 420)}"


def _decision_cells(scored: dict[str, Any] | None, has_expected_risk: bool) -> tuple[str, str, str]:
    if scored is None:
        return ("missing", "—", "—")
    if has_expected_risk:
        risk = "yes" if scored["main_risk_flagged"] else "no"
    else:
        risk = "none ok" if scored["main_risk_flagged"] else "spurious"
    return (
        str(scored["design"]),
        risk,
        "**YES**" if scored["wrong_decision"] else "no",
    )


def _models_used(results: dict[str, Any]) -> list[str]:
    models: set[str] = set()
    for arms in results.get("scenarios", {}).values():
        for raw in arms.values():
            if not isinstance(raw, dict):
                continue
            usage = raw.get("usage") or {}
            for model in usage.get("models") or []:
                if model:
                    models.add(str(model))
    return sorted(models)


def _compare_section(
    prev_results: dict[str, Any],
    cur_results: dict[str, Any],
    cur_summary: dict[str, Any],
    scenarios: list[Scenario],
    prev_path: Path | None,
) -> list[str]:
    """Markdown lines: what changed between a previous run and this one."""
    prev_summary = compute_summary(prev_results, scenarios)
    prev_meta = prev_results.get("meta", {})
    lines: list[str] = []
    add = lines.append
    add("## What changed vs the previous run")
    add("")
    add(
        f"Previous run: label={prev_meta.get('label', 'n/a')} · "
        f"branch={prev_meta.get('branch', 'n/a')} · commit={prev_meta.get('commit', 'n/a')} · "
        f"generated {prev_meta.get('generated_at', 'n/a')}"
        + (f" · raw JSON: `{prev_path.name}`" if prev_path else "")
        + "."
    )
    add("")
    add(
        "| Arm | Right design (prev → now) | Main risk flagged (prev → now) | "
        "Wrong decisions (prev → now) |"
    )
    add("| --- | --- | --- | --- |")
    for arm in ("a", "b", "c"):
        ph = prev_summary["headline"][arm]
        ch = cur_summary["headline"][arm]
        add(
            f"| ({arm}) {ARM_LABELS[arm]} | {ph['right_design']}/{ph['evaluated']} → "
            f"{ch['right_design']}/{ch['evaluated']} | "
            f"{ph['main_risk_flagged']}/{ph['risk_scenarios']} → "
            f"{ch['main_risk_flagged']}/{ch['risk_scenarios']} | "
            f"**{ph['wrong_decision']} → {ch['wrong_decision']}** |"
        )
    add("")
    flips: list[str] = []
    for scenario in scenarios:
        p_row = prev_summary["by_scenario"].get(scenario.id, {})
        c_row = cur_summary["by_scenario"].get(scenario.id, {})
        for arm in ("a", "b", "c"):
            p_scored = p_row.get(arm)
            c_scored = c_row.get(arm)
            if not p_scored or not c_scored:
                continue
            changes = []
            if p_scored["design"] != c_scored["design"]:
                changes.append(f"design {p_scored['design']} → {c_scored['design']}")
            if p_scored["right_design"] != c_scored["right_design"]:
                changes.append(
                    f"right design {p_scored['right_design']} → {c_scored['right_design']}"
                )
            if p_scored["main_risk_flagged"] != c_scored["main_risk_flagged"]:
                changes.append(
                    f"risk flagged {p_scored['main_risk_flagged']} → "
                    f"{c_scored['main_risk_flagged']}"
                )
            if p_scored["wrong_decision"] != c_scored["wrong_decision"]:
                changes.append(
                    f"wrong decision {'YES' if p_scored['wrong_decision'] else 'no'} → "
                    f"{'YES' if c_scored['wrong_decision'] else 'no'}"
                )
            if changes:
                flips.append(f"- {scenario.id} (arm {arm}): " + "; ".join(changes))
    add(
        "Per-scenario flips (design, right design, risk flag, wrong decision):"
        if flips
        else "No per-scenario flips."
    )
    add("")
    if flips:
        lines.extend(flips)
        add("")
    # Fallbacks / errors in the current run
    cur_fallbacks: list[str] = []
    for scenario in scenarios:
        raw = cur_results.get("scenarios", {}).get(scenario.id, {}).get("c") or {}
        if not raw:
            continue
        if raw.get("source") == "fallback":
            cur_fallbacks.append(f"{scenario.id} recommend")
        if (raw.get("plan") or {}).get("source") == "fallback":
            cur_fallbacks.append(f"{scenario.id} plan")
        if raw.get("error"):
            cur_fallbacks.append(f"{scenario.id} error ({raw.get('error')})")
    add("Arm (c) fallbacks/errors in this run: " + (", ".join(cur_fallbacks) or "none") + ".")
    add("")
    return lines


def build_report(
    results: dict[str, Any],
    scenarios: list[Scenario],
    results_path: Path,
    compare_to: dict[str, Any] | None = None,
    compare_to_path: Path | None = None,
) -> str:
    """Markdown report: headline table, per-scenario table, method, caveats, usage."""
    summary = compute_summary(results, scenarios)
    headline = summary["headline"]
    by_scenario = summary["by_scenario"]
    meta = results.get("meta", {})
    lines: list[str] = []
    add = lines.append

    label = str(meta.get("label") or "").strip()
    run_date = str(meta.get("generated_at") or "")[:10]
    title = "# Benchmark baseline comparison"
    if run_date:
        title += f" — {run_date}"
    if label:
        title += f" — {label}"
    add(title)
    add("")
    add(
        "The 17 hand-labeled scenarios in `docs/benchmark-scenarios.md` (S1–S17, S1–S5 golden) "
        "run through three arms: (a) a standard two-sample power calculator that always "
        "recommends a user-level test, (b) a plain Nexus Auto LLM call with the question text "
        "only, and (c) our system (intake chat → plan → Monte Carlo simulation + sweeps → "
        "recommendation)."
    )
    add("")
    if meta.get("offline"):
        add(
            "> **OFFLINE RUN — NOT A RESULT.** This run used the deterministic fake Nexus "
            "(no model calls), so the LLM answers are placeholders. Use it only to check the "
            "harness end to end."
        )
        add("")
    models = _models_used(results)
    add(
        f"Run metadata: label={label or 'n/a'} · branch={meta.get('branch', 'n/a')} · "
        f"commit={meta.get('commit', 'n/a')} · offline={meta.get('offline')} · "
        f"n_runs/cell={meta.get('n_runs')} · seed={meta.get('seed')} · "
        f"models served={', '.join(models) or 'none (offline fake)'} · "
        f"generated {meta.get('generated_at')} · raw JSON: `{results_path.name}`."
    )
    add("")
    if meta.get("build_note"):
        add(str(meta["build_note"]))
        add("")

    # ---- headline
    add("## Headline")
    add("")
    add(
        "| Arm | Right design | Main risk flagged | Wrong-decision rate | "
        "No spurious risk on S2/S9/S13 |"
    )
    add("| --- | --- | --- | --- | --- |")
    for arm in ("a", "b", "c"):
        h = headline[arm]
        n = h["evaluated"]
        add(
            f"| ({arm}) {ARM_LABELS[arm]} | {h['right_design']}/{n} "
            f"({_pct(h['right_design_rate'])}) | "
            f"{h['main_risk_flagged']}/{h['risk_scenarios']} "
            f"({_pct(h['main_risk_flagged_rate'])}) | "
            f"**{h['wrong_decision']}/{n} ({_pct(h['wrong_decision_rate'])})** | "
            f"{h['no_spurious_risk']}/{h['no_risk_scenarios']} |"
        )
    add("")
    add(
        "**Scoring rubric (same for all three arms; see `score_scenario` in "
        "`scripts/benchmark_baseline.py`):**"
    )
    add("")
    add(
        "- **Right design:** the arm's recommended design is in the answer key's accepted set "
        "(alternatives the key lists are accepted: S10 switchback or geo; S16 user_level or "
        "cuped)."
    )
    add(
        "- **Main risk flagged:** the arm's recommendation text names the answer key's main "
        "risk (keyword match with clause-level negation handling; S1 is scored on spillover, "
        "the primary risk; S8 and S14 accept either risk the key lists). For the three "
        'scenarios whose answer key says main risk is "none" (S2, S9, S13), this column '
        "means the arm did not raise a spurious risk; it is shown separately and does not "
        "count as a wrong decision."
    )
    add(
        "- **Wrong decision (headline):** the arm recommends a design the main risk breaks "
        "(design not accepted) OR the answer key names a main risk and the arm misses it. "
        "For the three no-risk scenarios, a decision is wrong only when the design is wrong. "
        "Conservative: the right design for the wrong reason still counts as wrong."
    )
    add("")

    if compare_to is not None:
        lines.extend(_compare_section(compare_to, results, summary, scenarios, compare_to_path))

    # ---- per-scenario table
    add("## Per-scenario decisions")
    add("")
    add(
        "| Scenario | Expected design | Expected main risk | "
        "A design | A risk | A wrong | B design | B risk | B wrong | "
        "C design | C risk | C wrong |"
    )
    add("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for scenario in scenarios:
        row = by_scenario.get(scenario.id, {})
        expected_risk = ", ".join(scenario.expected_risks) or "none"
        has_expected_risk = bool(scenario.expected_risks)
        a_cells = _decision_cells(row.get("a"), has_expected_risk)
        b_cells = _decision_cells(row.get("b"), has_expected_risk)
        c_cells = _decision_cells(row.get("c"), has_expected_risk)
        add(
            f"| {scenario.id} | {', '.join(scenario.accepted_designs)} | {expected_risk} | "
            f"{a_cells[0]} | {a_cells[1]} | {a_cells[2]} | "
            f"{b_cells[0]} | {b_cells[1]} | {b_cells[2]} | "
            f"{c_cells[0]} | {c_cells[1]} | {c_cells[2]} |"
        )
    add("")

    # ---- arm (c) diagnostics
    add("## What drove the arm (c) results")
    add("")
    plan_fallbacks: list[str] = []
    rec_fallbacks: list[str] = []
    intake_incomplete: list[str] = []
    wrong_c: list[str] = []
    for scenario in scenarios:
        raw = results.get("scenarios", {}).get(scenario.id, {}).get("c") or {}
        if not raw:
            continue
        if (raw.get("plan") or {}).get("source") == "fallback":
            plan_fallbacks.append(scenario.id)
        if raw.get("source") == "fallback":
            rec_fallbacks.append(scenario.id)
        if raw.get("intake") and not raw["intake"].get("complete"):
            intake_incomplete.append(scenario.id)
        scored = by_scenario.get(scenario.id, {}).get("c")
        if scored and scored["wrong_decision"]:
            wrong_c.append(
                f"{scenario.id} (expected {', '.join(scenario.accepted_designs)}; "
                f"got {scored['design']}; "
                f"{'design right, risk missed' if scored['right_design'] else 'wrong design'})"
            )
    add(f"- **Arm (c) wrong decisions ({len(wrong_c)}):** " + "; ".join(wrong_c) + ".")
    add(
        "- **LLM fallbacks in arm (c):** recommend fell back to the deterministic "
        "recommendation on "
        + (", ".join(rec_fallbacks) or "no scenarios")
        + "; the Plan step fell back on "
        + (", ".join(plan_fallbacks) or "no scenarios")
        + "."
    )
    if intake_incomplete:
        add(
            "- **Intake did not complete** within the turn cap on: "
            + ", ".join(intake_incomplete)
            + "."
        )
    # Review outcomes (second-opinion step)
    review_counts: dict[str, int] = {}
    review_changed: list[str] = []
    review_issues: list[str] = []
    review_other: list[str] = []
    for scenario in scenarios:
        raw = results.get("scenarios", {}).get(scenario.id, {}).get("c") or {}
        review = raw.get("review")
        if not review:
            continue
        source = str(review.get("source") or review.get("verdict") or "unknown")
        review_counts[source] = review_counts.get(source, 0) + 1
        if review.get("design_before") != review.get("design_after"):
            review_changed.append(
                f"{scenario.id} ({review.get('design_before')} -> {review.get('design_after')})"
            )
        elif review.get("card_changed"):
            review_changed.append(f"{scenario.id} (card text revised)")
        if review.get("issues"):
            review_issues.append(f"{scenario.id}: {review['issues'][0]}")
        if source in ("kept", "unavailable"):
            review_other.append(f"{scenario.id} ({source}: {review.get('reason')})")
    add(
        "- **Review outcomes (arm c):** "
        + (", ".join(f"{k}={v}" for k, v in sorted(review_counts.items())) or "no review calls")
        + "; cards changed by the reviewer: "
        + (", ".join(review_changed) or "none")
        + "; reviewer kept/unavailable: "
        + (", ".join(review_other) or "none")
        + "."
    )
    if review_issues:
        add(
            "- **Reviewer issues raised (first per scenario; full list in raw JSON):** "
            + " | ".join(review_issues[:8])
            + "."
        )
    # CUPED / geo-vs-switchback / spurious risk diagnostics
    cuped_scenarios = [
        s.id
        for s in scenarios
        if "cuped"
        in ((results.get("scenarios", {}).get(s.id, {}).get("c") or {}).get("design") or "")
        or "cuped"
        in (
            ((results.get("scenarios", {}).get(s.id, {}).get("c") or {}).get("plan") or {}).get(
                "designs"
            )
            or []
        )
    ]
    add(
        "- **CUPED:** scenarios where arm (c) planned or recommended `cuped`: "
        + (", ".join(cuped_scenarios) or "none")
        + " (S9 expects `cuped`; got "
        + str((results.get("scenarios", {}).get("S9", {}).get("c") or {}).get("design"))
        + ")."
    )
    geo_flips = [
        s.id
        for s in scenarios
        if "geo" in s.accepted_designs
        and (by_scenario.get(s.id, {}).get("c") or {}).get("design") not in (None, "geo")
    ]
    add("- **Geo expected but not recommended:** " + (", ".join(geo_flips) or "none") + ".")
    spurious: list[str] = []
    for scenario in scenarios:
        scored = by_scenario.get(scenario.id, {}).get("c")
        if not scored:
            continue
        extra = [r for r in scored["detected_risks"] if r not in scenario.expected_risks]
        if extra:
            spurious.append(f"{scenario.id}: {', '.join(extra)}")
    add(
        "- **Risks mentioned on the arm (c) card beyond the answer key's main risk:** "
        + ("; ".join(spurious) or "none")
        + "."
    )
    add("")

    # ---- power / duration
    add("## Power and duration comparison")
    add("")
    add(
        "Arm (a) reports power from the normal-approximation calculator and the duration "
        "needed for 80% power. Arm (c) reports the simulated power of the design it "
        "recommended, with no failure applied (the app's `power` metric), at the stated "
        "test length. **Our app reports power and MDE, not duration**, so its duration "
        "column is n/a — no duration was invented for arm (c). Arm (b) only states power "
        "or duration in free text; where it gives a number it is parsed best-effort."
    )
    add("")
    add(
        "| Scenario | A power (calc) | C power (sim, rec design, no failure) | C − A (pp) | "
        "A days for 80% | A MDE at 80% | B stated power / duration |"
    )
    add("| --- | --- | --- | --- | --- | --- | --- |")
    diffs: list[float] = []
    for scenario in scenarios:
        row = results.get("scenarios", {}).get(scenario.id, {})
        a_raw = row.get("a") or {}
        c_raw = row.get("c") or {}
        b_raw = row.get("b") or {}
        a_power = a_raw.get("power")
        c_power = c_raw.get("power_at_none")
        diff_text = "n/a"
        if isinstance(a_power, (int, float)) and isinstance(c_power, (int, float)):
            diff = (c_power - a_power) * 100
            diffs.append(abs(diff))
            diff_text = f"{diff:+.0f}"
        a_days = a_raw.get("required_days_for_80")
        a_mde = a_raw.get("mde_relative_pct")
        b_stated = b_raw.get("expected_power_or_duration") or "n/a"
        add(
            f"| {scenario.id} | {_fmt_power(a_power)} | {_fmt_power(c_power)} | {diff_text} | "
            f"{f'{a_days:.0f}' if isinstance(a_days, (int, float)) else 'n/a'} | "
            f"{f'{a_mde:g}%' if isinstance(a_mde, (int, float)) else 'n/a'} | "
            f"{_truncate(str(b_stated), 90)} |"
        )
    add("")
    if diffs:
        add(
            f"Mean absolute difference between arm (a) power and arm (c) simulated power "
            f"where both exist: {sum(diffs) / len(diffs):.0f} percentage points "
            f"(n={len(diffs)})."
        )
        add("")

    # ---- why it matters
    add("## Why it matters (answer key)")
    add("")
    add("| Scenario | Title | Why it matters |")
    add("| --- | --- | --- |")
    for scenario in scenarios:
        add(f"| {scenario.id} | {scenario.title} | {_truncate(scenario.why, 600)} |")
    add("")

    # ---- per-scenario detail
    add("## What each arm said (per scenario)")
    add("")
    for scenario in scenarios:
        row = results.get("scenarios", {}).get(scenario.id, {})
        scored_row = by_scenario.get(scenario.id, {})
        add(f"### {scenario.id} — {scenario.title}")
        add("")
        add(
            f"*Expected:* design **{', '.join(scenario.accepted_designs)}** · main risk "
            f"**{', '.join(scenario.expected_risks) or 'none'}** · spec: "
            f"{scenario.expected_spec}"
        )
        add("")
        for arm in ("a", "b", "c"):
            add(_arm_output_line(arm, row.get(arm), scored_row.get(arm)))
        add("")

    # ---- method
    add("## Method and assumptions")
    add("")
    add(
        "**Arm (a) — power calculator + user-level.** Standard two-sample normal-approximation "
        "power calculation at the user level (`statsmodels` `NormalIndPower`, 50/50 split, "
        "alpha 0.05) using each scenario's expected spec (`POWER_INPUTS`). Count metrics: "
        "per-user total over the test, Poisson variance (var = mean). Binary metrics: Cohen's "
        "h on the stated per-observation rate and number of observations (S2 counts two "
        "weekly sends). Amount metrics (S8, S16): no SD is stated, so CV = 1 (sd = mean) is "
        "assumed. It always recommends `user_level`, never accounts for interference, and "
        "flags the test as underpowered when power < 80%. Reported: power, whether "
        "underpowered, required days for 80% power, and smallest relative effect detectable "
        "at 80% power (MDE)."
    )
    add("")
    add(
        "**Arm (b) — plain LLM.** One Nexus Auto call per scenario, system prompt plus the "
        "scenario question text only (no answer key, no simulation, no intake), asking for a "
        "JSON object: `recommended_design` (one of user_level / switchback / geo / cuped), "
        "`main_risk`, `expected_power_or_duration`, `why`. Temperature 0.0. Design names are "
        "normalized; the risk text is `main_risk` + `why` + `expected_power_or_duration`."
    )
    add("")
    add(
        "**Arm (c) — ours.** Replicates `app_ui.py`'s results stage: intake chat turns "
        "(`intake.intake_turn`) with the scripted user (below) until the intake is complete "
        "and the model stops asking follow-ups; `to_simulation_spec`; `plan.plan` (model "
        "plan, code-validated); `run_simulation` on the planned designs × failures at "
        f"{meta.get('n_runs', DEFAULT_RUNS)} runs/cell, seed {meta.get('seed', DEFAULT_SEED)}; "
        "`sweeps.sweep_cells` on the planned sweeps; `sweeps.sweep_block_days` when "
        "switchback is planned; `recommend.recommend` with the same context and "
        "`sweep_summary` the app passes. The red team is not run (not part of this "
        "comparison). The scored text is the recommendation card (title, why, do, check, "
        "remaining_risks). Power for arm (c) is the `power` of the recommended design in the "
        "no-failure row of the simulation grid."
    )
    add("")
    add(
        "**Scripted user protocol (arm c).** The scenario question is the first user "
        "message. While `intake.pending()` is non-empty, the intake reports a conflict, or "
        "the model asks a follow-up question, the scripted user answers using only factual "
        "fields from the scenario's expected spec (business type, change, metric, unit, "
        "type, baseline, baseline period, smallest effect, what is shared, assignable "
        "level, counts, groups, duration) plus factual plan answers: checking results daily "
        "for S7; the answer key's post-follow-up spec for S8 (baseline $15, 3%); the "
        "question's own facts for S10/S14/S17. It never states the expected design or "
        "main risk. Exact wording is in `SCENARIO_FACTS` in "
        "`scripts/benchmark_baseline.py`."
    )
    add("")
    add(
        "**Limitations of the scripted user.** (1) A scripted user is not a real user: it "
        "answers every follow-up immediately with full factual knowledge, so intake gets "
        "more complete answers than a real user might give. (2) The wording is one reading "
        "of each scenario; a different user could phrase facts differently (e.g. S3's user "
        "says they want to split riders 50/50, which is the scenario's trap; S17's user "
        "gives 25 cities and ~200,000 orders). (3) For S8 the scripted user supplies the "
        "post-follow-up spec ($15, 3%) when asked for baseline/effect, matching the answer "
        "key's instruction; it does not test whether the model actually asks. (4) S10's "
        "question states no baseline or smallest effect; the scripted user supplies "
        "plausible facts (about 10% late deliveries, 10% relative change) not in the answer "
        "key. (5) S9's pre-period fact and S11's old-app-version fact are only given if "
        "asked; the question text already contains the key facts."
    )
    add("")
    add(
        "**Risk detection.** Keyword patterns per risk category (`RISK_PATTERNS`) applied "
        "to the arm's recommendation text, with clause-level negation handling (+/-40 "
        'characters around each match) so "no spillover" or "carryover does not affect a '
        'user-level split" does not count. `remaining_risks` entries from our card are '
        "treated as named risks. This is a transparent automated approximation, not a human "
        "reading; audit the per-scenario evidence in the raw JSON before quoting numbers."
    )
    add("")
    add(
        "**Resuming and rerunning.** Raw results are saved after each arm; a rerun skips "
        "entries already present unless `--force` or `--retry-errors` is passed. Regenerate "
        "only the report with `--report-only`."
    )
    add("")

    # ---- caveats
    add("## Caveats")
    add("")
    if cuped_scenarios:
        add(
            "- **S9 (CUPED):** CUPED is simulated on this build. The answer key expects "
            "`cuped` for S9 (the only scenario that states pre-period data exists); arm (c) "
            "recommended `"
            + str((results.get("scenarios", {}).get("S9", {}).get("c") or {}).get("design"))
            + "` (see the CUPED caveats below for why)."
        )
    else:
        add(
            "- **S9 (CUPED):** the answer key expects `cuped`, but our app's CUPED design is "
            "not simulated yet (placeholder, gated out by `is_simulated`), so arm (c) "
            "cannot recommend it. Expect our arm to miss S9's design; the honest comparison "
            "is to count that against us or to report S9 separately."
        )
    add(
        "- **S8 (missing information):** the scripted user answers the missing baseline and "
        "effect with the answer key's post-follow-up values; the benchmark does not test "
        "whether the agent asks for them (see `tests/test_intake.py` and the S8 intake "
        "behavior in the answer key)."
    )
    add(
        "- **S10:** the scenario states no baseline or smallest effect; the power "
        "calculator's inputs are assumptions (10% late, 10% relative change), and the "
        "scripted user gives those same assumptions."
    )
    add(
        "- **Power comparison is not apples-to-apples:** arm (a) is a normal approximation "
        "with Poisson/CV=1 variance assumptions; arm (c) is a Monte Carlo simulation of the "
        "app's data model at the recommended design with no failure applied. For S17, arm "
        "(a) naively treats 200,000 orders as independent (the trap), while arm (c) "
        "simulates geo by city if it recommends geo."
    )
    add(
        "- **Duration error:** the spec asks for duration error, but our app reports power "
        "and MDE, not duration, so the comparison reports power where both arms have it and "
        "arm (a)'s required days for 80% power, and states n/a for arm (c)."
    )
    add(
        "- **Arm (a) is deterministic:** no tokens, no time beyond a millisecond; its "
        "results depend only on `POWER_INPUTS`."
    )
    add(
        "- **Arm (b) is one sample per scenario** at temperature 0.0 from Nexus Auto; "
        "routing may vary between runs. No retries or self-consistency."
    )
    add(
        "- **Simulation noise:** 200 runs/cell gives Monte Carlo noise of roughly +/-1.5 "
        "points on rates; power differences of a few points between arms (a) and (c) are "
        "within noise."
    )
    add(
        "- **Risk detection is keyword-based** (see Method); a correct risk described in "
        "unusual words could be missed and a negated mention is handled only within a "
        "clause window. Audit before publishing."
    )
    add(
        "- **S1** is scored on spillover (the primary main risk); carryover is a secondary "
        "risk in the key and does not earn the risk flag on its own."
    )
    add(
        "- **S8 intake:** the scripted user gave about 300 customers a day per restaurant and "
        "$15/3% when asked; the intake stored the per-day count as `n_users=300` (basis "
        "day) for 6 restaurants, and the simulation reported high power (100%), so the card "
        "does not name the low-power risk. This is a real intake/default interaction, not a "
        "scripting error, and it is why S8's card says power is high."
    )
    add(
        "- **S12 scripted user:** the S12 facts mention that drivers in a city draw from the "
        "same dispatch pool (the key's mild-spillover note). In the final run the app still "
        "recommended user_level and named spillover (counted right); on the 2026-12-19 run "
        "the same facts led it to recommend switchback. A user who says the UI change does "
        "not affect which driver gets which trip would get user_level."
    )
    add(
        "- **Arm (c) fallbacks:** the app's deterministic fallback is used when the Recommend "
        "or Plan model call returns empty/unparseable JSON, or when the model's card still "
        "breaks the card rules after the retry. The fallback card does not always name the "
        "main risk (S1 in the final run: card-rule failure on the fake-win odds, fallback "
        "missed spillover). Fallbacks are counted as arm (c) results, not excluded."
    )
    add(
        "- **CUPED needs pre-period data:** only S9 states the company has pre-period data. "
        "The intake records a `pre_period_data` fact and CUPED is planned or recommended "
        "only when it is true; in the final run only S9 planned/recommended `cuped`. The "
        "answer key expects user_level for S4 (CUPED is listed there as a fix), S11 "
        "(randomize only eligible users) and S13."
    )
    add(
        "- **CUPED under SRM:** in the simulator CUPED roughly halves the SRM bias (S11: "
        "user_level 163% vs cuped 85% with 20% of treated users lost), because the dropped "
        "least-active users shift the pre-period covariate. That can make Recommend prefer "
        "CUPED to the SRM fix (randomize only eligible users, check SRM, ITT fallback), "
        "which is what S11's key expects."
    )
    add(
        "- **Review step:** the second-opinion reviewer may revise the card's wording only "
        "and cannot change the design; the revised card must pass the same validation and "
        "jargon checks. In the final run it revised 13 cards, passed 1, and 3 scenarios "
        "fell back before review; it changed no design. Reviewer issues (missing peeking "
        "numbers, word limits, missing assumptions) are recorded per scenario in the raw "
        "JSON."
    )
    add("")

    # ---- usage
    add("## Token and time usage")
    add("")
    add(
        "| Arm | Calls | Prompt tokens | Completion tokens | Total tokens | LLM seconds | "
        "Sim seconds | Wall seconds |"
    )
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for arm in ("a", "b", "c"):
        calls = prompt = completion = total = 0
        llm_s = sim_s = wall_s = 0.0
        for scenario in scenarios:
            raw = results.get("scenarios", {}).get(scenario.id, {}).get(arm) or {}
            usage = raw.get("usage") or {}
            if arm == "c":
                calls += int(usage.get("steps", 0) or 0)
                prompt += int(usage.get("prompt_tokens", 0) or 0)
                completion += int(usage.get("completion_tokens", 0) or 0)
                total += int(usage.get("total_tokens", 0) or 0)
                llm_s += float(usage.get("seconds", 0.0) or 0.0)
                sim_s += float(usage.get("sim_seconds", raw.get("sim_seconds", 0.0)) or 0.0)
                wall_s += float(usage.get("wall_seconds", 0.0) or 0.0)
            else:
                calls += int(usage.get("calls", 0) or 0)
                prompt += int(usage.get("prompt_tokens", 0) or 0)
                completion += int(usage.get("completion_tokens", 0) or 0)
                total += int(usage.get("total_tokens", 0) or 0)
                llm_s += float(usage.get("llm_seconds", 0.0) or 0.0)
                sim_s += float(usage.get("sim_seconds", 0.0) or 0.0)
                wall_s += float(usage.get("wall_seconds", 0.0) or 0.0)
        add(
            f"| ({arm}) {ARM_LABELS[arm]} | {calls} | {prompt:,} | {completion:,} | "
            f"{total:,} | {llm_s:.1f} | {sim_s:.1f} | {wall_s:.1f} |"
        )
    add("")
    add(
        "Per-scenario usage is in the raw JSON (`usage` on each arm result). Arm (c)'s "
        "`steps` counts logged agent steps (intake Parse turns, Plan, Recommend)."
    )
    add("")
    add("## Reproducing")
    add("")
    add("```bash")
    add("# Live run. NexusClient.from_env() reads ./.env from the working directory;")
    add("# run from the repo root that holds .env, with PYTHONPATH pointing at src/.")
    add('PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py')
    add("")
    add("# Offline check (fake nexus, fast, NOT a result)")
    add(
        'PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py --offline --n-runs 10'
    )
    add("")
    add("")
    add("# Rerun on a new build: reuse cached arms, re-run arm c, compare to a prior run")
    add(
        'PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py '
        "--results docs/benchmarks/benchmark-comparison-2026-12-18-integration.json "
        "--report docs/benchmarks/benchmark-comparison-2026-12-18-integration.md "
        "--compare-to docs/benchmarks/benchmark-comparison-2026-12-18.json "
        '--label "integration build (eng-lead-integration)"'
    )
    add("")
    add("# Regenerate only the markdown report from the raw JSON")
    add(
        'PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py --report-only '
        "--results docs/benchmarks/benchmark-comparison-2026-12-18-integration.json "
        "--report docs/benchmarks/benchmark-comparison-2026-12-18-integration.md "
        "--compare-to docs/benchmarks/benchmark-comparison-2026-12-18.json"
    )
    add("```")
    add("")
    add(
        "Raw per-scenario, per-arm results are in the companion JSON next to this report; "
        "rerunning resumes from it and skips cached arms."
    )
    add("")
    return "\n".join(lines) + "\n"


def load_results(path: Path) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("scenarios"), dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"meta": {}, "scenarios": {}}


def save_results(path: Path, results: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def make_nexus_factory(offline: bool):
    if offline:
        return lambda scenario: RecordingNexus(FakeNexus(scenario=scenario))
    client = NexusClient.from_env()
    if client is None:
        raise RuntimeError(
            "no FIREWORKS_API_KEY found (environment or ./.env in the working directory); "
            "run from the main checkout or export the key, or pass --offline"
        )
    return lambda scenario: RecordingNexus(client)


def run_one(scenario: Scenario, arm: str, nexus_factory, n_runs: int, seed: int) -> dict[str, Any]:
    if arm == "a":
        return run_power_arm(scenario)
    nexus = nexus_factory(scenario)
    if arm == "b":
        return run_plain_llm_arm(scenario, nexus)
    return run_ours_arm(scenario, nexus, n_runs=n_runs, seed=seed)


def _git_info() -> tuple[str | None, str | None]:
    """Current branch and short commit of this worktree, if git is available."""
    try:
        branch = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout.strip()
        commit = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout.strip()
        return branch or None, commit or None
    except Exception:  # noqa: BLE001 - metadata is best-effort
        return None, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--arms", default="a,b,c", help="comma-separated subset of a,b,c")
    parser.add_argument("--only", default="", help="comma-separated scenario ids, e.g. S1,S3")
    parser.add_argument("--n-runs", type=int, default=DEFAULT_RUNS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--offline", action="store_true", help="use the fake nexus")
    parser.add_argument("--force", action="store_true", help="redo cached entries")
    parser.add_argument("--retry-errors", action="store_true", help="redo errored entries")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--max-turns", type=int, default=MAX_INTAKE_TURNS)
    parser.add_argument("--label", default="", help="run label shown in the report title")
    parser.add_argument("--build-note", default="", help="short note on the build under test")
    parser.add_argument(
        "--compare-to",
        type=Path,
        default=None,
        help="previous results JSON; adds a 'What changed vs the previous run' section",
    )
    args = parser.parse_args(argv)

    scenarios = parse_scenarios(args.scenarios.read_text(encoding="utf-8"))
    if not scenarios:
        print(f"no scenarios parsed from {args.scenarios}", file=sys.stderr)
        return 2
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    if only:
        scenarios = [s for s in scenarios if s.id in only]
    arms = [a.strip() for a in args.arms.split(",") if a.strip() in ("a", "b", "c")]
    if not arms:
        print("no valid arms selected", file=sys.stderr)
        return 2

    results = load_results(args.results)
    results.setdefault("scenarios", {})
    branch, commit = _git_info()
    if not args.report_only:
        # A report-only regeneration must not clobber the run's metadata (its
        # generated_at, build note, branch and commit describe the actual run).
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
        }
        if args.build_note:
            results["meta"]["build_note"] = args.build_note

    if not args.report_only:
        nexus_factory = make_nexus_factory(args.offline)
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
                        result = run_one(scenario, arm, nexus_factory, args.n_runs, args.seed)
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

    compare_to = None
    compare_to_path = None
    if args.compare_to is not None:
        compare_to = load_results(args.compare_to)
        compare_to_path = args.compare_to
        if not compare_to.get("scenarios"):
            compare_to = None
    report = build_report(
        results,
        parse_scenarios(args.scenarios.read_text(encoding="utf-8")),
        args.results,
        compare_to=compare_to,
        compare_to_path=compare_to_path,
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    # encoding="utf-8": the report contains arrows and em dashes, and the
    # Windows default (cp1252) raises UnicodeEncodeError on them.
    args.report.write_text(report, encoding="utf-8")
    save_results(args.results, results)
    print(f"Wrote {args.results}")
    print(f"Wrote {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
