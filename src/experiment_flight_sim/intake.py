"""LLM-driven intake: interview the user and turn the answers into a spec.

The model runs the conversation: it decides what to ask next, notices
contradictions (e.g. the metric changing between turns), and returns updated
field values, conflicts, and its reply as JSON. Plain code still validates
every value, tracks pending/declined fields, labels defaults, and owns the
confirm card — the model never invents numbers, schema, or estimators.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Baseline period choices, in days (per teammate's intake spec).
PERIOD_DAYS: dict[str, int] = {
    "day": 1,
    "week": 7,
    "two_weeks": 14,
    "month": 30,
    "year": 365,
}
PERIOD_LABELS: dict[str, str] = {
    period: period.replace("_", " ") for period in PERIOD_DAYS
}

_DEFAULT_N_UNITS = 50_000
_DEFAULT_N_CLUSTERS = 20
_DEFAULT_DAYS = 28

# The period a customer count was stated over. "total" is a plain headcount
# for the whole test; the rest mean a rate ("1,800 customers a day"). A stated
# count in another unit is kept with its basis instead of being declined —
# declining it silently falls back to the 50,000 default (S8).
N_USERS_BASES: tuple[str, ...] = ("total", *PERIOD_DAYS)

SIMULATION_DEFAULTS: dict[str, Any] = {
    "n_users": _DEFAULT_N_UNITS,
    "n_regions": _DEFAULT_N_CLUSTERS,
    "days": _DEFAULT_DAYS,
    # The engine expects a per-unit-per-day baseline.
    "baseline": 0.8 / 7.0,
    "true_effect": 0.03,
    "split": 0.5,
    "spillover_leak": 0.30,
    "srm_loss": 0.05,
    "peek_daily": 7,
    "novelty_mult": 3.0,
    "novelty_half_life": 5.0,
    "carryover": 0.50,
    # CUPED pre-period length in days (approved 2026-12-18; see
    # docs/interface-contract.md). Default: a pre period as long as the test.
    "pre_days": _DEFAULT_DAYS,
}

# What users share that lets one user's treatment affect another (spillover).
INTERFERENCE_OPTIONS: tuple[str, ...] = (
    "none",
    "shared_supply",
    "social_ties",
    "shared_account",
    "shared_location",
)
# Finest level the change can be assigned at.
TARGET_LEVELS: tuple[str, ...] = ("user", "account", "location", "everyone")

# Intake collects facts about the business, not a design choice. A declined
# interference is "unknown", never "none" — the plan treats unknown
# conservatively, as if interference were possible.
INTAKE_DEFAULTS: dict[str, Any] = {
    "business_type": "unspecified",
    "change": "unspecified",
    "metric": "unspecified",
    "metric_unit": "per user per week",
    "metric_type": "count",
    "baseline": 0.8,
    "baseline_period": "week",
    "minimum_effect_pct": 3.0,
    "interference": ["unknown"],
    "target_level": "user",
    "n_users": _DEFAULT_N_UNITS,
    "n_users_basis": "total",
    "n_groups": 1,
    "group_label": "",
    "group_size": None,
    "interference_note": "",
    "pre_period_data": None,
    "duration_days": _DEFAULT_DAYS,
}

FIELD_NAMES: tuple[str, ...] = (
    "business_type",
    "change",
    "metric",
    "metric_unit",
    "metric_type",
    "baseline",
    "baseline_period",
    "minimum_effect_pct",
    "interference",
    "target_level",
    "n_users",
    "duration_days",
    "n_groups",
    "group_label",
    "group_size",
    "n_users_basis",
    "interference_note",
    "pre_period_data",
)

# Always required (unless declined).
CORE_FIELDS: tuple[str, ...] = (
    "business_type",
    "change",
    "metric",
    "metric_unit",
    "metric_type",
    "baseline",
    "baseline_period",
    "minimum_effect_pct",
    "interference",
    "target_level",
    "n_users",
    "duration_days",
)
# Required only when interference is not "none" or target_level is not "user".
GROUP_FIELDS: tuple[str, ...] = ("n_groups", "group_label")
# Optional context, never blocking.
OPTIONAL_FIELDS: tuple[str, ...] = (
    "group_size",
    "n_users_basis",
    "interference_note",
    "pre_period_data",
)

# Agent-only risk likelihood ratings (never part of the simulation contract).
# Intake infers how likely each failure mode is for this user; the UI shows a
# "likely HIGH/MEDIUM/LOW/NONE for you" subtitle per crash-test column.
RISK_KEYS: tuple[str, ...] = ("spillover", "peeking", "carryover", "srm")
RISK_LEVELS: tuple[str, ...] = ("none", "low", "medium", "high")
# Conservative default when the facts say nothing either way: absence of a
# mention is not absence of a risk, so an unrated risk is "low", never "none".
DEFAULT_RISK_LEVEL = "low"
_RISK_KEY_ALIASES: dict[str, str] = {
    "spillover": "spillover",
    "interference": "spillover",
    "leakage": "spillover",
    "peeking": "peeking",
    "peek": "peeking",
    "early_peeking": "peeking",
    "carryover": "carryover",
    "carry_over": "carryover",
    "carry-over": "carryover",
    "srm": "srm",
    "sample_ratio_mismatch": "srm",
    "sample ratio mismatch": "srm",
}
_RISK_WHY_MAX_CHARS = 80

FALLBACK_QUESTIONS: dict[str, str] = {
    "business_type": "What kind of business is this for?",
    "change": "What change do you want to test?",
    "metric": "What is the primary metric — the number that tells you the test worked?",
    "metric_unit": (
        "What units is that metric measured in (for example, orders per user "
        "per week, or % of sessions)?"
    ),
    "metric_type": "Is that metric a count, a binary rate/percentage, or an amount?",
    "baseline": "What is that metric's value today, in those units?",
    "baseline_period": (
        "What time period is that baseline for — a day, week, two weeks, month, or year?"
    ),
    "minimum_effect_pct": "What is the smallest lift that would matter to you, in percent?",
    "interference": (
        "Do users affect each other in this test — for example shared couriers or "
        "drivers, shared inventory, social ties, team or account seats, or a "
        "physical location — or is nothing shared?"
    ),
    "target_level": (
        "What is the finest thing the change can be assigned to — each user, each "
        "account or team, each store or region, or only everyone at once?"
    ),
    "n_users": "About how many customers or users are in the test?",
    "n_groups": "How many groups (cities, stores, accounts, teams) are there?",
    "group_label": "What do you call those groups — cities, stores, companies, friend groups?",
    "group_size": "About how many users are in each group?",
    "interference_note": "Can you describe how users affect each other?",
    "duration_days": "How long can the test run, in days?",
}

_INTAKE_PROMPT_TEMPLATE = """You are the intake step of an experiment-design simulator.
Interview the user in plain English and collect FACTS about their business and test.
You do not choose, recommend or judge designs — the simulator does that.

Return ONLY a single JSON object with these keys:
- "fields": object of newly stated or corrected values, using only these keys:
  - "business_type": string, the kind of business or industry
    (e.g., "e-commerce", "B2B SaaS", "marketplace")
  - "change": string, the treatment being tested
    (e.g., "free delivery instead of a $2.99 fee")
  - "metric": string, the primary metric name
    (e.g., "orders", "sales revenue", "upgrade rate")
  - "metric_unit": string, the metric's unit and time basis
    (e.g., "orders per user per week", "USD per account per month",
    "% of active users")
  - "metric_type": "count", "binary", or "amount" (percentages and rates are "binary")
  - "baseline": number, the metric's current value in those units. For
    "binary" metrics give a share between 0 and 1 (10% -> 0.10).
    (e.g., 0.8 for 0.8 orders per user per week, 0.10 for 10%)
  - "baseline_period": "day", "week", "two_weeks", "month", or "year" —
    the time period the baseline value is stated over
  - "minimum_effect_pct": number, the smallest lift worth detecting, as a percent
    (3 means 3%)
  - "interference": list of what users share that lets one user's treatment
    affect another. Use values from "none", "shared_supply" (shared couriers,
    drivers, inventory or capacity), "social_ties" (friends, peers, networks),
    "shared_account" (teammates on one account or seats), "shared_location"
    (people in the same store, region or zone). Use ["none"] when nothing is shared.
  - "interference_note": string, optional specifics of how users affect each other
    (e.g., "couriers are shared within a city")
  - "target_level": the finest thing the change can be assigned to:
    "user" (each user independently), "account" (each account/team/company
    together), "location" (each store/region/city together), or "everyone"
    (only the whole population at once)
  - "n_users": integer, how many people/customers can be assigned to an arm —
    never events (transactions, orders, visits, sessions)
  - "n_users_basis": "total", "day", "week", "two_weeks", "month", or "year" —
    the period the n_users count was stated over. Use "total" when the user
    gave the count over the whole test or the whole customer base. Always send
    it in the same "fields" object as n_users.
  - "n_groups": integer, how many groups at the target level (cities, stores,
    accounts, teams); 1 when there are no groups
  - "group_size": integer, typical number of users per group (optional)
  - "pre_period_data": true only when the user says they have data on the SAME
    users from before the test (past purchases, past activity, e.g. "last 3
    months of history"); false when they say they do not; omit or null when
    they do not mention it. Never ask a separate question for this.
  - "group_label": string, what a group is called (e.g., "city", "store",
    "company", "friend group")
  - "duration_days": integer, planned test length in days
- "declined": list of field names the user explicitly said they don't know or cannot provide
- "conflicts": list of objects {"field", "previous", "new", "question"} for any new
  information that contradicts a value already collected (e.g., the metric was
  "sales revenue" but the baseline answer implies "orders"). Do NOT overwrite a
  conflicting field in "fields" until the user resolves it; ask about it in "reply".
- "reply": string, your next message to the user. Ask one focused follow-up
  question for the most important missing required field, clarify a conflict, or,
  when every required field is collected or declined, tell the user to confirm
  the setup below.
- "ready": boolean, true only when every required field is collected or declined.
- "risk_ratings": object rating how likely each of four problems is for THIS
  experiment, inferred from the facts and conversation. Always include all four
  keys, each {"level": "none" | "low" | "medium" | "high", "why": short plain
  phrase for the user, a few words}:
  - "spillover": treated users' effect leaks to control users who share a
    resource — couriers, drivers, inventory, capacity, a location (e.g., why:
    "couriers are shared within a city"). Rate it high ONLY when the user's
    own words name a shared, limited resource or close collaboration between
    users; when they have not, rate it low or medium and say why in a few
    plain words. Never invent a shared resource the user did not mention.
  - "srm": sample ratio mismatch — some treated users never get the change
    (old app versions, eligibility rules, broken logging) (e.g., why: "the
    change only reaches users on the new app version").
  - "peeking": someone reads results before the test ends and may stop at the
    first win (e.g., why: "a manager checks the dashboard daily").
  - "carryover": the effect lingers after treatment stops — promos, loyalty,
    habits, pricing (e.g., why: "promo offers may keep customers coming back").

Required fields (ask about every one unless the user declines it):
__REQUIRED_FIELDS__.
Conditional fields: "n_groups" and "group_label" are required when interference
is not ["none"] or target_level is not "user". Otherwise "n_groups", "group_label",
"group_size", "interference_note" and "pre_period_data" are optional.

Rules:
- Never recommend, rank or promise designs. Do not say which randomization level
  or test design is best, and do not name designs as advice (e.g., do not say
  "customer-level randomization is usually best" or "a switchback would fix this").
  If the user asks what design they should use, say the simulation will compare
  candidate designs and move on.
- Never ask the user to choose a randomization unit or design. Ask for the facts:
  what is shared between users, what the change can be targeted at, and the counts
  at those levels.
- When you ask what the change can be assigned to, name every level in prose,
  finest first: each customer/user individually, each account/team, each
  city/store/region, only everyone at once. Record the finest level the user
  says is possible, not the first option they agree to. If the user says
  "city by city", check whether individual customers could be split too, and
  record "user" only if they say yes.
- If the user says the change can only go to everyone at once, ask whether it
  could be turned on group by group (city by city, store by store); if yes, set
  target_level to "location".
- Only use what the user said; never guess a number they did not give.
- n_users counts people/customers who could be assigned to an arm, never events
  (transactions, orders, visits, sessions). Never compute or derive a count
  yourself — do not multiply rates by days, stores or users; store only numbers
  the user stated. If the user gives only event volumes, ask how many unique
  customers that is, or record n_users in declined.
- When the user states the customer count over a period (e.g. "300 customers a
  day", "5,000 customers a week"), store that stated number in n_users and set
  n_users_basis to that period — never rescale or multiply it yourself. Then
  ask one follow-up: about how many unique customers is that over the whole
  test? When the user answers, store that number with n_users_basis "total".
- Never decline or omit n_users while the user has stated a customer count in
  some period, even when they say they don't track unique customers: keep the
  stated count with its n_users_basis, and say in your reply that the count is
  per day / per week and that unique customers may differ. Record n_users in
  declined only when no customer count in any unit was given.
- Every value you acknowledge or use in "reply" MUST also appear in "fields"
  under its exact key. Acknowledging it in prose is not enough — if you say
  "50,000 customers", you must also set "fields": {"n_users": 50000}.
- When the user answers a question you asked, store that answer in "fields" in
  the same turn.
- Never claim the intake is complete or say "that covers everything required"
  while the current state's "missing_required" list is non-empty. Set "ready"
  to false and ask about the first missing required field instead.
- The metric, its unit, and the baseline must refer to the same thing. If the
  user switches metric (e.g., from revenue to orders) or gives a baseline in
  different units than the metric, record a conflict and ask the user to confirm
  before changing the stored value.
- Ask about the kind of business early if it is not yet known.
- If the user says they don't know or cannot provide a value, put that field
  name in "declined" and leave it out of "fields". If they decline interference,
  record "interference" in "declined" — do not set it to ["none"].
- Rate the four risks yourself from the facts and conversation. NEVER ask the
  user to rate a risk or mention the ratings in your questions. Rate a risk
  medium or high even when the user never mentioned it if the facts make it
  plausible: shared couriers, drivers, inventory or locations suggest
  spillover; a pricing, promo or loyalty change suggests carryover; an
  app-version rollout, eligibility rule or messy logging suggests srm; a
  manager checking a dashboard or a plan to stop at the first win suggests
  peeking. Absence of a mention is NOT absence of a risk.
- Use "none" only when the facts clearly rule the risk out (e.g., nothing is
  shared, the change stops completely, results are read only once at the end).
  When the facts say nothing either way, use "low" — never "none" by default.
  Update the ratings as the conversation reveals new facts. Keep each "why" to
  one short plain phrase with no statistics jargon.
- Record numbers in the period the user stated them and set "baseline_period";
  do not convert periods yourself — the app converts the baseline to a daily
  value. For a binary baseline stated as a percent, store the share (10% -> 0.10).
- No markdown, no explanation — JSON only."""

INTAKE_SYSTEM_PROMPT = _INTAKE_PROMPT_TEMPLATE.replace(
    "__REQUIRED_FIELDS__", ", ".join(CORE_FIELDS)
)


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip().replace("%", "").replace(",", "").replace("$", "")
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _to_bool(value: Any) -> bool | None:
    """Parse a yes/no fact; None when absent or unclear."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "y"):
            return True
        if lowered in ("false", "no", "n"):
            return False
    return None


_INTERFERENCE_WORDS: dict[str, tuple[str, ...]] = {
    "shared_supply": (
        "supply", "courier", "driver", "inventory", "stock", "capacity",
        "shared resource", "limited resource",
    ),
    "social_ties": ("social", "friend", "network", "peer", "neighbor"),
    "shared_account": ("account", "team", "seat", "company", "organization"),
    "shared_location": (
        "location", "region", "city", "store", "restaurant", "market", "zone",
        "geo", "cluster", "neighborhood", "shop",
    ),
}


def _normalize_interference(value: Any) -> list[str] | None:
    """What users share, as a list of INTERFERENCE_OPTIONS values."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return None
    out: list[str] = []
    for item in value:
        text = _clean_text(item)
        if text is None:
            continue
        lowered = text.lower()
        if lowered in ("none", "nothing", "no", "independent", "n/a"):
            out.append("none")
            continue
        if lowered in INTERFERENCE_OPTIONS:
            out.append(lowered)
            continue
        for option, words in _INTERFERENCE_WORDS.items():
            if any(word in lowered for word in words):
                out.append(option)
                break
    if not out:
        return None
    out = list(dict.fromkeys(out))
    if len(out) > 1 and "none" in out:
        out.remove("none")
    return out


def _normalize_target_level(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in TARGET_LEVELS:
        return lowered
    if any(w in lowered for w in ("everyone", "all at once", "whole population", "global",
                                  "everybody", "company-wide", "all users")):
        return "everyone"
    if any(w in lowered for w in ("account", "team", "company", "seat")):
        return "account"
    if any(w in lowered for w in ("location", "store", "restaurant", "city", "region",
                                  "market", "zone", "geo", "cluster", "neighborhood")):
        return "location"
    if any(w in lowered for w in ("user", "individual", "person", "customer")):
        return "user"
    return None


def _normalize_metric_type(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower()
    if lowered in ("count", "binary", "amount"):
        return lowered
    if any(k in lowered for k in ("percent", "%", "rate", "proportion", "binary")):
        return "binary"
    amount_words = ("amount", "revenue", "currency", "dollar", "usd", "money", "sales")
    if any(k in lowered for k in amount_words):
        return "amount"
    if any(k in lowered for k in ("count", "number", "orders", "events", "integer")):
        return "count"
    return None


def _normalize_baseline_period(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower().replace("-", " ").replace("_", " ")
    if lowered in ("day", "daily", "per day", "1 day"):
        return "day"
    if lowered in ("week", "weekly", "per week", "7 days"):
        return "week"
    if lowered in ("two weeks", "two  weeks", "biweekly", "fortnight", "14 days"):
        return "two_weeks"
    if lowered in ("month", "monthly", "per month", "30 days"):
        return "month"
    if lowered in ("year", "yearly", "annual", "annually", "per year", "365 days"):
        return "year"
    return None


def _normalize_n_users_basis(value: Any) -> str | None:
    """The period a customer count was stated over (see N_USERS_BASES)."""
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower().replace("-", " ").replace("_", " ")
    if lowered in ("total", "overall", "in total", "all", "whole test",
                   "entire test", "all customers", "whole customer base"):
        return "total"
    return _normalize_baseline_period(lowered)


def parse_extraction(payload: Any) -> dict[str, Any]:
    """Keep only known, valid fields from an LLM extraction payload."""
    if not isinstance(payload, Mapping):
        raise ValueError("extraction payload must be a JSON object")

    out: dict[str, Any] = {}
    for name in ("business_type", "change", "metric", "metric_unit"):
        cleaned = _clean_text(payload.get(name))
        if cleaned:
            out[name] = cleaned

    metric_type = _normalize_metric_type(payload.get("metric_type"))
    if metric_type:
        out["metric_type"] = metric_type

    period = _normalize_baseline_period(payload.get("baseline_period"))
    if period:
        out["baseline_period"] = period

    baseline = _to_number(payload.get("baseline"))
    if baseline is not None:
        if metric_type == "binary" and 1 < baseline <= 100:
            baseline = baseline / 100.0  # tolerate a percent given as "10"
        if metric_type == "binary":
            if 0 <= baseline <= 1:
                out["baseline"] = baseline
        elif baseline > 0:
            out["baseline"] = baseline

    effect = _to_number(payload.get("minimum_effect_pct"))
    if effect is not None and effect != 0:
        out["minimum_effect_pct"] = effect

    interference = _normalize_interference(payload.get("interference"))
    if interference:
        out["interference"] = interference

    target_level = _normalize_target_level(payload.get("target_level"))
    if target_level:
        out["target_level"] = target_level

    for name in ("n_users", "n_groups", "group_size"):
        value = _to_number(payload.get(name))
        if value is not None and value > 0:
            out[name] = int(round(value))

    basis = _normalize_n_users_basis(payload.get("n_users_basis"))
    if basis:
        out["n_users_basis"] = basis

    for name in ("group_label", "interference_note"):
        cleaned = _clean_text(payload.get(name))
        if cleaned:
            out[name] = cleaned

    pre_period = _to_bool(payload.get("pre_period_data"))
    if pre_period is not None:
        out["pre_period_data"] = pre_period

    duration = _to_number(payload.get("duration_days"))
    if duration is not None and 1 <= duration <= 90:
        out["duration_days"] = int(round(duration))

    return out


def _normalize_risk_key(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower().replace(" ", "_")
    return _RISK_KEY_ALIASES.get(lowered) or _RISK_KEY_ALIASES.get(text.lower())


def _normalize_risk_level(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower()
    return lowered if lowered in RISK_LEVELS else None


def _clean_risk_why(value: Any) -> str:
    """One short plain line: collapse whitespace, drop a trailing period, cap length."""
    text = _clean_text(value)
    if text is None:
        return ""
    line = " ".join(text.split())
    if line.endswith("."):
        line = line[:-1].rstrip()
    if len(line) > _RISK_WHY_MAX_CHARS:
        cut = line[:_RISK_WHY_MAX_CHARS]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        line = cut.rstrip(",;:") + "…"
    return line


def parse_risk_ratings(value: Any) -> dict[str, dict[str, str]]:
    """Validate the agent-only risk ratings; drop unknown keys and bad levels.

    Shape: {risk: {"level": "none"|"low"|"medium"|"high", "why": short phrase}}
    for a subset of RISK_KEYS. Missing or invalid entries are dropped, never
    defaulted here; callers that need a value use IntakeSession.risk_rating().
    """
    if not isinstance(value, Mapping):
        return {}
    out: dict[str, dict[str, str]] = {}
    for raw_key, raw_rating in value.items():
        key = _normalize_risk_key(raw_key)
        if key is None:
            continue
        if isinstance(raw_rating, Mapping):
            level = _normalize_risk_level(raw_rating.get("level"))
            why = _clean_risk_why(
                raw_rating.get("why")
                if raw_rating.get("why") is not None
                else raw_rating.get("reason")
            )
        elif isinstance(raw_rating, str):
            # Tolerate {"spillover": "high"} with no phrase.
            level = _normalize_risk_level(raw_rating)
            why = ""
        else:
            continue
        if level is None:
            continue
        out[key] = {"level": level, "why": why}
    return out


# Shared-resource words: the user's own words must name one of these (or a
# close collaboration) before a HIGH spillover rating is kept (#24). A bare
# "shared" is not enough — "nothing is shared" must not count.
_SHARING_RESOURCES: tuple[str, ...] = (
    "staff",
    "employee",
    "worker",
    "courier",
    "driver",
    "stock",
    "inventory",
    "supply",
    "supplies",
    "capacity",
    "vehicle",
    "fleet",
    "truck",
    "table",
    "seat",
    "slot",
    "appointment",
    "server",
    "kitchen",
    "restaurant",
    "warehouse",
    "equipment",
    "budget",
    "bandwidth",
    "parking",
    "account",
    "team",
    "pool",
    "machine",
    "room",
    "bed",
    "resource",
    "location",
    "place",
    "neighborhood",
    "area",
    "store",
    "shop",
    "venue",
)
# Words that connect people to that resource (or to each other).
_SHARING_RELATIONS: tuple[str, ...] = (
    "shar",
    "pool",
    "compete",
    "limited",
    "scarce",
    "same",
    "common",
    "together",
)
_COLLABORATION_MARKERS: tuple[str, ...] = ("collaborat", "work together")
_NEGATION = re.compile(
    r"\b(?:no|not|nothing|never|none|neither|nor|without|"
    r"don't|doesn't|didn't|isn't|aren't|wasn't|weren't|won't|can't|cannot)\b"
)

SPILLOVER_DOWNGRADED_WHY = "no shared or limited resource was mentioned"


def sharing_evidence(user_text: str) -> list[str]:
    """User-message clauses that name a shared resource or close collaboration.

    Returns the matched clause text (the user's own words), so a HIGH
    spillover rating can show exactly what matched. Negated clauses ("nothing
    is shared", "customers don't share drivers") do not count, and a bare
    "shared" without a resource does not either.
    """
    text = str(user_text or "")
    clauses = [part.strip() for part in re.split(r"[.!?;:\n—–]+", text)]
    evidence: list[str] = []
    for clause in clauses:
        if not clause:
            continue
        low = clause.lower()
        if _NEGATION.search(low):
            continue
        if any(marker in low for marker in _COLLABORATION_MARKERS):
            evidence.append(clause)
            continue
        has_resource = any(resource in low for resource in _SHARING_RESOURCES)
        has_relation = any(relation in low for relation in _SHARING_RELATIONS)
        if has_resource and has_relation:
            evidence.append(clause)
    return evidence


def _mentions_sharing(user_text: str) -> bool:
    """True when the user's own words name sharing or close collaboration."""
    return bool(sharing_evidence(user_text))


def clamp_spillover_rating(
    ratings: Mapping[str, Mapping[str, object]] | None,
    *,
    user_text: str,
) -> Mapping[str, Mapping[str, object]] | None:
    """#24: a HIGH spillover rating needs sharing evidence in the user's words.

    The rating model may not invent a shared resource: a HIGH spillover
    rating is kept only when some user message names one (or close
    collaboration). Otherwise it is downgraded to medium with a plain why.
    Model-written notes (interference, interference_note, shared_resource) are
    deliberately NOT evidence — counting them would let the model bypass the
    clamp with its own prose. The kept (or downgraded) rating carries an
    ``evidence`` list with the user-message clauses that matched.
    """
    if not ratings:
        return ratings
    spillover = ratings.get("spillover")
    if not isinstance(spillover, Mapping):
        return ratings
    if str(spillover.get("level") or "").strip().lower() != "high":
        return ratings
    evidence = sharing_evidence(user_text)
    out = dict(ratings)  # type: ignore[arg-type]
    if evidence:
        kept = dict(spillover)
        kept["evidence"] = evidence
        out["spillover"] = kept
        return out
    out["spillover"] = {
        "level": "medium",
        "why": SPILLOVER_DOWNGRADED_WHY,
    }
    return out


def _clean_declined(value: Any, extracted: Mapping[str, Any]) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    clean = [
        name
        for name in value
        if isinstance(name, str) and name in FIELD_NAMES and name not in extracted
    ]
    return list(dict.fromkeys(clean))


def _clean_conflicts(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    out: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        name = item.get("field")
        if not isinstance(name, str) or name not in FIELD_NAMES:
            continue
        previous = item.get("previous")
        if previous is None:
            continue
        previous_text = str(previous).strip()
        new_text = str(item.get("new", "")).strip()
        # A conflict needs a real previous value that differs from the new one.
        if not previous_text or previous_text.lower() in ("none", "null", "n/a"):
            continue
        if not new_text or new_text == previous_text:
            continue
        conflict = {
            "field": name,
            "previous": previous_text,
            "new": new_text,
            "question": str(item.get("question", "")).strip(),
        }
        out.append(conflict)
    return out


_UNKNOWN_WORDS: tuple[str, ...] = (
    "unknown", "not sure", "unsure", "don't know", "dont know", "do not know",
    "no idea", "can't say", "cannot say", "n/a",
)


def _is_unknown_value(value: Any) -> bool:
    """True when the model answered an enum field with an 'unknown' value."""
    if isinstance(value, str):
        lowered = value.lower()
        return any(word in lowered for word in _UNKNOWN_WORDS)
    if isinstance(value, list):
        return any(_is_unknown_value(item) for item in value)
    return False


def parse_intake_response(payload: Any) -> dict[str, Any]:
    """Validate one LLM intake turn: fields, declined, conflicts, reply, ready."""
    if not isinstance(payload, Mapping):
        raise ValueError("intake payload must be a JSON object")

    raw_fields = payload.get("fields") or {}
    fields = parse_extraction(raw_fields)
    conflicts = _clean_conflicts(payload.get("conflicts"))

    # A conflicting field must not be overwritten until the user resolves it.
    conflicted = {c["field"] for c in conflicts}
    for name in conflicted:
        fields.pop(name, None)

    declined = _clean_declined(payload.get("declined"), fields)
    # Models sometimes answer an enum field with "unknown"/"not sure" instead
    # of putting it in declined; treat that as a decline so the field does not
    # stay pending forever.
    if isinstance(raw_fields, Mapping):
        for name in ("interference", "target_level"):
            if (
                name not in fields
                and name not in declined
                and _is_unknown_value(raw_fields.get(name))
            ):
                declined.append(name)

    return {
        "fields": fields,
        "declined": declined,
        "conflicts": conflicts,
        "reply": _clean_text(payload.get("reply")) or "",
        "ready": bool(payload.get("ready")),
        # Agent-only notes; never a required or declined field.
        "risk_ratings": parse_risk_ratings(payload.get("risk_ratings")),
    }


def extract_json(text: str) -> dict[str, Any]:
    """Parse the model's JSON, tolerating code fences and stray prose."""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise ValueError("no JSON object found in model output")


def intake_messages(chat: list[dict[str, str]], session: IntakeSession) -> list[dict[str, str]]:
    """System prompt with the current state, plus the conversation so far."""
    state = json.dumps(
        {
            "extracted": session.extracted,
            "declined": session.declined,
            "conflicts": session.conflicts,
            "missing_required": session.pending(),
            # Agent-only notes the model refines as the conversation goes.
            "risk_ratings": session.risk_ratings,
        },
        sort_keys=True,
    )
    system = (
        f"{INTAKE_SYSTEM_PROMPT}\n\n"
        f"Current state (do not re-ask fields already extracted): {state}"
    )
    return [{"role": "system", "content": system}, *chat]


# Token cap for one Parse call. Reasoning models routed by Nexus Auto can spend
# 1,000+ hidden reasoning tokens before writing the JSON (see nexus.py).
INTAKE_MAX_TOKENS = 4096

INTAKE_RETRY_NOTE = (
    "Your last reply was not valid JSON. Return ONLY the JSON object for the "
    "conversation so far — no prose."
)
JSON_RESPONSE_FORMAT = {"type": "json_object"}


def intake_turn(
    nexus: Any,
    chat: list[dict[str, str]],
    session: IntakeSession,
    log: Any = None,
) -> dict[str, Any]:
    """Run the conversational intake model call for one chat turn.

    Asks the model for a JSON object and retries once if the reply is not
    parseable JSON. If the first reply was cut off by the token cap
    (``finish_reason == "length"``, typically a reasoning model spending the
    budget on hidden reasoning), the retry resends the same messages with
    double the budget; otherwise it adds a corrective note. Raises ValueError
    if both attempts fail.
    """
    messages = intake_messages(chat, session)
    response = nexus.complete(
        messages,
        log=log,
        step="Parse",
        response_format=JSON_RESPONSE_FORMAT,
        max_tokens=INTAKE_MAX_TOKENS,
    )
    # #24: only the user's own words (all of them, not just the latest turn)
    # can justify a HIGH spillover rating — never the model's own notes.
    user_text = " ".join(
        str(m.get("content") or "") for m in chat if m.get("role") == "user"
    )
    try:
        result = parse_intake_response(extract_json(response.text))
    except ValueError:
        if getattr(response, "finish_reason", None) == "length":
            retry, budget = messages, INTAKE_MAX_TOKENS * 2
        else:
            retry = [*messages, {"role": "user", "content": INTAKE_RETRY_NOTE}]
            budget = INTAKE_MAX_TOKENS
        response = nexus.complete(
            retry,
            log=log,
            step="Parse",
            response_format=JSON_RESPONSE_FORMAT,
            max_tokens=budget,
        )
        result = parse_intake_response(extract_json(response.text))
    result["risk_ratings"] = clamp_spillover_rating(
        result.get("risk_ratings"), user_text=user_text
    )
    return result


def fallback_question(field_name: str) -> str:
    """Template question used only when the model returns no reply."""
    return FALLBACK_QUESTIONS.get(field_name, "Could you tell me a bit more about the experiment?")


def _plural(label: str) -> str:
    if label.endswith("y"):
        return label[:-1] + "ies"
    if label.endswith("s"):
        return label
    return label + "s"


def _count_conflict_texts(
    n_users: int, n_groups: int, group_size: int, culprit: str, group_label: str
) -> tuple[str, str, str]:
    """Plain-words texts for a count inconsistency (previous, new, question)."""
    singular = group_label.strip() or "group"
    plural = _plural(singular)
    users = f"{n_users:,}"
    groups = f"{n_groups:,}"
    size = f"{group_size:,}"
    per_group = f"{round(n_users / n_groups):,}"
    implied_groups = f"{round(n_users / group_size):,}"
    implied_users = f"{n_groups * group_size:,}"
    if culprit == "group_size":
        question = (
            f"{users} users across {groups} {plural} is about {per_group} per "
            f"{singular}, but you said {size} — which is right?"
        )
        return f"{per_group} per {singular}", f"{size} per {singular}", question
    if culprit == "n_groups":
        question = (
            f"{users} users at {size} per {singular} is about {implied_groups} "
            f"{plural}, but you said {groups} — which is right?"
        )
        return f"{implied_groups} {plural}", f"{groups} {plural}", question
    question = (
        f"{groups} {plural} × {size} users per {singular} is {implied_users} "
        f"users, but you said {users} — which is right?"
    )
    return f"{implied_users} users", f"{users} users", question


@dataclass
class IntakeSession:
    """State of one interview: extracted fields, declined fields, conflicts."""

    extracted: dict[str, Any] = field(default_factory=dict)
    declined: list[str] = field(default_factory=list)
    conflicts: list[dict[str, str]] = field(default_factory=list)
    # Agent-only likelihood ratings {risk: {"level", "why"}}; see RISK_KEYS.
    risk_ratings: dict[str, dict[str, str]] = field(default_factory=dict)
    # The last model turn's "ready" flag: True only when the model says every
    # required field is collected or declined. The app waits for it (and for a
    # reply with no question) before showing the confirm card, so the card does
    # not jump ahead of a turn the model still wants to clarify something on.
    ready: bool = False

    def update(self, result: Mapping[str, Any]) -> None:
        """Merge one parsed intake turn (see parse_intake_response) into the session."""
        if not isinstance(result, Mapping):
            raise ValueError("intake result must be a JSON object")

        fields = dict(result.get("fields") or {})
        # Only fields already stored can conflict with new information.
        conflicts = [
            c for c in result.get("conflicts") or [] if c.get("field") in self.extracted
        ]
        for conflict in conflicts:
            fields.pop(conflict["field"], None)
        declined = [n for n in result.get("declined") or [] if n in FIELD_NAMES]
        # A new n_users without a basis is a plain total: do not carry a
        # previous per-period basis over to a fresh number.
        if "n_users" in fields and "n_users_basis" not in fields:
            fields["n_users_basis"] = "total"

        self.extracted.update(fields)
        for name in declined:
            if name not in self.extracted and name not in self.declined:
                self.declined.append(name)
        # A field that has since been extracted is no longer declined.
        self.declined = [n for n in self.declined if n not in self.extracted]
        # Conflicts on fields that were just updated are resolved.
        self.conflicts = [c for c in self.conflicts if c["field"] not in fields]
        for conflict in conflicts:
            self.conflicts = [c for c in self.conflicts if c["field"] != conflict["field"]]
            self.conflicts.append(conflict)
        self._check_count_consistency(fields)
        # Risk ratings refine turn by turn: re-validate (update() may be called
        # with a raw payload) and keep earlier ratings for risks not re-sent.
        self.risk_ratings.update(parse_risk_ratings(result.get("risk_ratings")))
        # Readiness is per turn, not cumulative: the latest turn's flag wins.
        self.ready = bool(result.get("ready"))

    def _check_count_consistency(self, new_fields: Mapping[str, Any]) -> None:
        """Reject contradictory n_users / n_groups / group_size (>20% apart).

        The conflicting field is not stored; a conflict is raised so the user
        resolves it, like any other discrepancy. Any change to one of the three
        counts re-opens the check and clears a previous count conflict, so a
        user who fixes a different number is not stuck with a stale warning.
        """
        keys = ("n_users", "n_groups", "group_size")
        if any(k in new_fields for k in keys):
            self.conflicts = [c for c in self.conflicts if c.get("source") != "counts"]
        if str(self.extracted.get("n_users_basis") or "total") != "total":
            # A per-period count ("300 customers a day") is not a headcount,
            # so the n_groups x group_size product check does not apply; the
            # confirm-card note (n_users_note) explains what the number means.
            return
        if not all(k in self.extracted for k in keys):
            return
        n_users = int(self.extracted["n_users"])
        n_groups = int(self.extracted["n_groups"])
        group_size = int(self.extracted["group_size"])
        if n_users <= 0 or n_groups <= 0 or group_size <= 0:
            return
        implied = n_groups * group_size
        if abs(implied - n_users) / n_users <= 0.20:
            return
        # Flag whichever of the three the user just gave; fall back to the
        # group-size figure, which is the usual culprit.
        culprit = next(
            (k for k in ("group_size", "n_groups", "n_users") if k in new_fields),
            "group_size",
        )
        self.extracted.pop(culprit, None)
        previous, new, question = _count_conflict_texts(
            n_users, n_groups, group_size, culprit, str(self.extracted.get("group_label") or "")
        )
        self.conflicts = [c for c in self.conflicts if c["field"] != culprit]
        self.conflicts.append({
            "field": culprit,
            "previous": previous,
            "new": new,
            "question": question,
            "source": "counts",
        })

    def _needs_groups(self) -> bool:
        """n_groups/group_label matter unless nothing is shared and users are targeted."""
        interference = self.extracted.get("interference")
        if interference is None:
            # Not stated yet, or declined: unknown is treated conservatively.
            return True
        values = [interference] if isinstance(interference, str) else list(interference)
        if values == ["none"]:
            return self.extracted.get("target_level", "user") != "user"
        return True

    def required_fields(self) -> list[str]:
        """Core fields, plus the group fields when the facts call for them."""
        required = list(CORE_FIELDS)
        if self._needs_groups():
            required.extend(GROUP_FIELDS)
        return required

    def pending(self) -> list[str]:
        """Required fields still missing (neither extracted nor declined)."""
        required = set(self.required_fields())
        return [
            n
            for n in FIELD_NAMES
            if n in required and n not in self.extracted and n not in self.declined
        ]

    def complete(self) -> bool:
        """True when every required field is resolved (extracted or declined)."""
        return not self.pending()

    def values(self) -> dict[str, Any]:
        """Extracted fields with intake defaults filling any gaps."""
        merged = dict(INTAKE_DEFAULTS)
        merged.update(self.extracted)
        if "group_size" not in self.extracted:
            n_users = int(merged.get("n_users") or 0)
            n_groups = int(merged.get("n_groups") or 1)
            merged["group_size"] = max(1, n_users // max(1, n_groups)) if n_users else None
        return merged

    def defaults_used(self) -> list[str]:
        """Required fields that will be filled from defaults, not the user."""
        return [n for n in self.required_fields() if n not in self.extracted]

    def risk_rating(self, risk: str) -> dict[str, str]:
        """Stored rating for one risk (see RISK_KEYS), else the conservative default.

        Always returns {"level", "why"}. A risk the model never rated is "low"
        with an empty phrase — absence of a mention is not absence of a risk.
        """
        if risk not in RISK_KEYS:
            raise ValueError(f"unknown risk: {risk!r}")
        rating = self.risk_ratings.get(risk)
        if rating:
            return dict(rating)
        return {"level": DEFAULT_RISK_LEVEL, "why": ""}


def to_daily(value: float, period_days: float, metric_type: str) -> float:
    """Convert a baseline stated over ``period_days`` to a per-day value.

    count/amount are linear (value / period_days); binary rates compound
    geometrically (1 - (1 - value) ** (1 / period_days)).
    """
    if period_days <= 0:
        raise ValueError("period_days must be positive")
    if metric_type == "binary":
        if not 0 <= value <= 1:
            raise ValueError("binary baseline must be between 0 and 1")
        return 1.0 - (1.0 - value) ** (1.0 / period_days)
    if metric_type in ("count", "amount"):
        if value < 0:
            raise ValueError("baseline must be non-negative")
        return value / period_days
    raise ValueError(f"unknown metric_type: {metric_type!r}")


def to_test_length(daily: float, n_days: float, metric_type: str) -> float:
    """Convert a per-day baseline to the value accumulated over ``n_days``."""
    if n_days <= 0:
        raise ValueError("n_days must be positive")
    if metric_type == "binary":
        if not 0 <= daily <= 1:
            raise ValueError("binary daily baseline must be between 0 and 1")
        return 1.0 - (1.0 - daily) ** n_days
    if metric_type in ("count", "amount"):
        if daily < 0:
            raise ValueError("daily baseline must be non-negative")
        return daily * n_days
    raise ValueError(f"unknown metric_type: {metric_type!r}")


def describe_baseline(
    value: float, baseline_period: str, n_days: int, metric_type: str
) -> str:
    """Human-readable conversion of a baseline to the test-length value."""
    period = _normalize_baseline_period(baseline_period) or "week"
    period_days = PERIOD_DAYS[period]
    daily = to_daily(value, period_days, metric_type)
    over = to_test_length(daily, n_days, metric_type)
    label = PERIOD_LABELS[period]
    if metric_type == "binary":
        # Yes/no metric: the per-period chance repeats, so say what "at least
        # once" comes to over the test (#15), e.g. "20.0% each week, so about
        # 36.0% at least once over 2 weeks".
        periods = n_days / period_days
        if periods >= 1 and periods == int(periods):
            count = int(periods)
            unit = label if count == 1 or label.endswith("s") else f"{label}s"
            span = f"{count} {unit}"
        else:
            span = f"your {int(n_days)}-day test"
        return (
            f"{value * 100:.1f}% each {label}, so about {over * 100:.1f}% "
            f"at least once over {span}"
        )
    return (
        f"{value:g} per {label} means about {over:.2f} per unit "
        f"over your {int(n_days)}-day test"
    )


def n_users_note(
    values: Mapping[str, Any], *, defaulted: Sequence[str] = ()
) -> str | None:
    """Confirm-card note about the customer count; None when it is a plain total.

    Two cases must never be silent (S8):

    - the count was stated over a period ("about 1,800 customers a day"): the
      simulation uses the stated number as the count of distinct customers —
      the fewest it could be. If most are different people each period, the
      real number over the test is higher (and the test would catch smaller
      changes), so say so.
    - the count was never given in any unit and will be filled from the
      50,000 default: the power numbers depend directly on it, so the card
      must say so loudly instead of silently running with a placeholder.
    """
    n_users = values.get("n_users")
    basis = _normalize_n_users_basis(values.get("n_users_basis")) or "total"
    if basis != "total" and isinstance(n_users, (int, float)) and n_users > 0:
        count = int(n_users)
        label = PERIOD_LABELS[basis]
        days = int(values.get("duration_days") or 0)
        upper = ""
        if days > 0:
            periods = max(1, round(days / PERIOD_DAYS[basis]))
            upper = (
                f" Over the {days}-day test the real number could be up to about "
                f"{count * periods:,} if most are different people each {label}."
            )
        return (
            f"You said about {count:,} customers per {label}. The simulation uses "
            f"{count:,} as the number of distinct customers — the fewest it could "
            f"be.{upper}"
        )
    if "n_users" in defaulted:
        return (
            f"No customer count was given, so {_DEFAULT_N_UNITS:,} is a placeholder. "
            "How well the test can detect your effect depends directly on this "
            "number — edit it if you can."
        )
    return None


def to_simulation_spec(values: Mapping[str, Any]) -> dict[str, Any]:
    """Map intake facts onto the run_simulation spec keys (contract unchanged)."""
    spec = dict(SIMULATION_DEFAULTS)
    metric_type = values.get("metric_type") or "count"
    n_users = int(values.get("n_users", spec["n_users"]))
    n_groups = values.get("n_groups")
    spec["n_users"] = n_users
    spec["n_regions"] = max(1, int(n_groups)) if n_groups else 1
    spec["days"] = int(values.get("duration_days") or spec["days"])
    period = _normalize_baseline_period(values.get("baseline_period")) or "week"
    spec["baseline"] = to_daily(
        float(values["baseline"]), PERIOD_DAYS[period], metric_type
    )
    spec["true_effect"] = float(values["minimum_effect_pct"]) / 100.0
    spec["metric_type"] = metric_type
    return spec


# --------------------------------------------------------------- Plan (local rules)
# Plain code picks candidate designs from the intake facts. The intake model
# never recommends a design; this step is logged as a local "Plan" step.

SOCIAL_NOTE = (
    "Friend-network spillover is only approximated: the spillover model leaks "
    "within regions."
)
UNKNOWN_NOTE = (
    "Interference is unknown, so the plan is conservative and assumes spillover "
    "is possible."
)
GLOBAL_NOTE = (
    "Global-only rollouts can only be tested by alternating over time; not "
    "supported yet."
)
NEED_GROUPS_NOTE = (
    "Group-level designs need at least 2 groups; only user-level is runnable."
)
# Switchback alternates a handful of whole groups over time. Beyond this many
# groups the design is not sensible and the simulation's per-group fixed
# effects matrix gets very slow (e.g. 1,200 groups never finishes).
SWITCHBACK_MAX_GROUPS = 50
TOO_MANY_GROUPS_NOTE = (
    f"Switchback is for a handful of whole groups; more than {SWITCHBACK_MAX_GROUPS} "
    "groups is too many, so it is not offered."
)


@dataclass(frozen=True)
class Plan:
    """Candidate designs for one intake, what the user would naively run, notes."""

    designs: list[str]
    preferred_design: str | None
    notes: list[str] = field(default_factory=list)


def plan_designs(values: Mapping[str, Any]) -> Plan:
    """Pick candidate designs from business facts (not a design question).

    Rules:
    - user_level is a candidate only when the change can be assigned per user.
    - Nothing shared + user target -> user_level only.
    - Shared supply/location + user target -> user_level, switchback (+ geo).
    - Shared account/team seats -> user_level + geo; no switchback (flipping a
      feature inside a team over time is not a real design).
    - Social ties -> no switchback; geo only for a named real grouping; note
      that friend-network spillover is only approximated.
    - Account/location target -> switchback + geo (no user_level: you cannot
      split users inside the group).
    - Everyone at once -> no user-level; switchback only with >= 2 groups,
      otherwise no runnable design.
    - geo is gated on its real plug-in (is_simulated); while it is a stub the
      plan notes that it fits but is not simulated.
    - preferred_design is user_level whenever it is a candidate (standard
      practice, the design Recommend pushes back from).
    """
    raw = values.get("interference")
    if isinstance(raw, str):
        raw = [raw]
    raw = [str(v) for v in (raw or ["unknown"])]
    if not raw or "unknown" in raw:
        shared: list[str] = []
        unknown = True
    else:
        shared = [v for v in raw if v in INTERFERENCE_OPTIONS and v != "none"]
        unknown = False

    target = values.get("target_level") or "user"
    if target not in TARGET_LEVELS:
        target = "user"
    n_groups = int(values.get("n_groups") or 1)
    days = int(values.get("duration_days") or 28)
    group_label = str(values.get("group_label") or "").strip()
    has_groups = n_groups >= 2
    too_many_groups = n_groups > SWITCHBACK_MAX_GROUPS
    can_switchback = has_groups and days >= 2 and not too_many_groups

    # Local import: simulation imports intake, so a module-level import cycles.
    from experiment_flight_sim.simulation import is_simulated

    geo_available = is_simulated("geo", "none")
    notes: list[str] = []
    if unknown:
        notes.append(UNKNOWN_NOTE)
    if "social_ties" in shared:
        notes.append(SOCIAL_NOTE)

    def add_geo(designs: list[str], fits: bool) -> None:
        if fits and geo_available:
            designs.append("geo")

    if target == "everyone":
        if not has_groups:
            notes.append(GLOBAL_NOTE)
            return Plan([], None, notes)
        designs: list[str] = []
        if can_switchback:
            designs.append("switchback")
        elif too_many_groups:
            notes.append(TOO_MANY_GROUPS_NOTE)
        add_geo(designs, has_groups)
        if not designs:
            notes.append(GLOBAL_NOTE)
            return Plan([], None, notes)
        preferred = "user_level" if "user_level" in designs else None
        return Plan(designs, preferred, notes)

    has_interference = unknown or bool(shared)
    designs = []
    if target == "user":
        designs.append("user_level")
        if has_interference:
            wants_switchback = (
                "shared_account" not in shared and "social_ties" not in shared
            )
            if wants_switchback:
                if can_switchback:
                    designs.append("switchback")
                elif not has_groups:
                    notes.append(NEED_GROUPS_NOTE)
                elif too_many_groups:
                    notes.append(TOO_MANY_GROUPS_NOTE)
            if "social_ties" in shared:
                # Only a real, named grouping (cities, schools) justifies geo.
                label = group_label.lower()
                geo_fits = has_groups and bool(label) and label not in (
                    "friend group", "friends", "friend network", "social group",
                )
            else:
                geo_fits = has_groups
            add_geo(designs, geo_fits)
        return Plan(designs, "user_level", notes)

    # target is account or location: users inside a group cannot be split.
    allow_switchback = "shared_account" not in shared and "social_ties" not in shared
    if allow_switchback and can_switchback:
        designs.append("switchback")
    elif allow_switchback and too_many_groups:
        notes.append(TOO_MANY_GROUPS_NOTE)
    add_geo(designs, has_groups)
    if not designs:
        if not has_groups:
            notes.append("Group-level designs need at least 2 groups; nothing is runnable.")
        else:
            notes.append("No runnable design for this setup.")
        return Plan([], None, notes)
    preferred = "user_level" if "user_level" in designs else None
    return Plan(designs, preferred, notes)
