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
from collections.abc import Mapping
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
}

INTAKE_DEFAULTS: dict[str, Any] = {
    "business_type": "unspecified",
    "change": "unspecified",
    "metric": "unspecified",
    "metric_unit": "per user per week",
    "metric_type": "count",
    "baseline": 0.8,
    "baseline_period": "week",
    "minimum_effect_pct": 3.0,
    "experiment_unit": "user",
    "n_units": _DEFAULT_N_UNITS,
    "n_clusters": _DEFAULT_N_CLUSTERS,
    "units_per_cluster": _DEFAULT_N_UNITS // _DEFAULT_N_CLUSTERS,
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
    "experiment_unit",
    "n_units",
    "n_clusters",
    "units_per_cluster",
    "duration_days",
)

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
    "experiment_unit": (
        "What gets randomized in the test — users, accounts, regions, or time windows?"
    ),
    "n_units": "About how many units can be in the test?",
    "n_clusters": "How many regions or groups are those units split across?",
    "units_per_cluster": "About how many units are in each region or group?",
    "duration_days": "How long can the test run, in days?",
}

_INTAKE_PROMPT_TEMPLATE = """You are the intake step of an experiment-design simulator.
Interview the user in plain English until you have the details needed to simulate their A/B test.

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
  - "experiment_unit": "user", "account", "region", or "window" — what gets randomized
  - "n_units": integer, how many randomization units are available for the test
    (users, accounts, regions, or time windows)
  - "n_clusters": integer, how many clusters/groups those units sit in
    (e.g., regions, accounts, teams)
  - "units_per_cluster": integer, typical number of units per cluster
    (e.g., users per region, seats per account)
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

Required fields (ask about every one unless the user declines it):
__REQUIRED_FIELDS__.

Rules:
- Only use what the user said; never guess a number they did not give.
- Every value you acknowledge or use in "reply" MUST also appear in "fields"
  under its exact key. Acknowledging it in prose is not enough — if you say
  "users are the randomization unit", you must also set
  "fields": {"experiment_unit": "user"}.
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
  name in "declined" and leave it out of "fields".
- Record numbers in the period the user stated them and set "baseline_period";
  do not convert periods yourself — the app converts the baseline to a daily
  value. For a binary baseline stated as a percent, store the share (10% -> 0.10).
- No markdown, no explanation — JSON only."""

INTAKE_SYSTEM_PROMPT = _INTAKE_PROMPT_TEMPLATE.replace(
    "__REQUIRED_FIELDS__", ", ".join(FIELD_NAMES)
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


def _normalize_experiment_unit(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower()
    if "account" in lowered or "team" in lowered or "company" in lowered:
        return "account"
    if "user" in lowered or "individual" in lowered or "person" in lowered:
        return "user"
    if "region" in lowered or "geo" in lowered or "cluster" in lowered:
        return "region"
    if "window" in lowered or "switchback" in lowered or "time" in lowered:
        return "window"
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

    unit = _normalize_experiment_unit(payload.get("experiment_unit"))
    if unit:
        out["experiment_unit"] = unit

    for name in ("n_units", "n_clusters", "units_per_cluster"):
        value = _to_number(payload.get(name))
        if value is not None and value > 0:
            out[name] = int(round(value))

    duration = _to_number(payload.get("duration_days"))
    if duration is not None and 1 <= duration <= 90:
        out["duration_days"] = int(round(duration))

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


def parse_intake_response(payload: Any) -> dict[str, Any]:
    """Validate one LLM intake turn: fields, declined, conflicts, reply, ready."""
    if not isinstance(payload, Mapping):
        raise ValueError("intake payload must be a JSON object")

    fields = parse_extraction(payload.get("fields") or {})
    conflicts = _clean_conflicts(payload.get("conflicts"))

    # A conflicting field must not be overwritten until the user resolves it.
    conflicted = {c["field"] for c in conflicts}
    for name in conflicted:
        fields.pop(name, None)

    return {
        "fields": fields,
        "declined": _clean_declined(payload.get("declined"), fields),
        "conflicts": conflicts,
        "reply": _clean_text(payload.get("reply")) or "",
        "ready": bool(payload.get("ready")),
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
    try:
        return parse_intake_response(extract_json(response.text))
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
        return parse_intake_response(extract_json(response.text))


def fallback_question(field_name: str) -> str:
    """Template question used only when the model returns no reply."""
    return FALLBACK_QUESTIONS.get(field_name, "Could you tell me a bit more about the experiment?")


@dataclass
class IntakeSession:
    """State of one interview: extracted fields, declined fields, conflicts."""

    extracted: dict[str, Any] = field(default_factory=dict)
    declined: list[str] = field(default_factory=list)
    conflicts: list[dict[str, str]] = field(default_factory=list)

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
        declined = list(result.get("declined") or [])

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

    def pending(self) -> list[str]:
        """Fields still missing (neither extracted nor declined)."""
        return [
            n
            for n in FIELD_NAMES
            if n not in self.extracted and n not in self.declined
        ]

    def complete(self) -> bool:
        """True when every field is resolved (extracted or declined)."""
        return not self.pending()

    def values(self) -> dict[str, Any]:
        """Extracted fields with intake defaults filling any gaps."""
        merged = dict(INTAKE_DEFAULTS)
        merged.update(self.extracted)
        return merged

    def defaults_used(self) -> list[str]:
        """Fields that will be filled from defaults, not the user."""
        return [n for n in FIELD_NAMES if n not in self.extracted]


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
        return (
            f"{value * 100:.1f}% per {label} means about {over * 100:.1f}% "
            f"over your {int(n_days)}-day test"
        )
    return (
        f"{value:g} per {label} means about {over:.2f} per unit "
        f"over your {int(n_days)}-day test"
    )


def to_simulation_spec(values: Mapping[str, Any]) -> dict[str, Any]:
    """Map intake values onto the run_simulation spec keys."""
    spec = dict(SIMULATION_DEFAULTS)
    unit = values.get("experiment_unit") or "user"
    n_units = int(values.get("n_units", spec["n_users"]))
    n_clusters = values.get("n_clusters")
    units_per_cluster = values.get("units_per_cluster")
    metric_type = values.get("metric_type") or "count"

    if unit == "region":
        spec["n_regions"] = n_units
        spec["n_users"] = int(n_units * int(units_per_cluster or 1))
    else:
        spec["n_users"] = n_units
        if n_clusters:
            spec["n_regions"] = int(n_clusters)
        elif unit == "account":
            spec["n_regions"] = n_units

    spec["days"] = int(values.get("duration_days") or spec["days"])
    period = _normalize_baseline_period(values.get("baseline_period")) or "week"
    spec["baseline"] = to_daily(
        float(values["baseline"]), PERIOD_DAYS[period], metric_type
    )
    spec["true_effect"] = float(values["minimum_effect_pct"]) / 100.0
    spec["metric_type"] = metric_type
    return spec


_UNIT_DESIGNS: dict[str, tuple[str, ...]] = {
    "user": ("user_level", "switchback"),
    "account": ("geo", "switchback"),
    "region": ("geo", "switchback"),
    "window": ("switchback", "user_level"),
}


def unit_to_designs(unit: str | None) -> list[str]:
    """Candidate designs given a randomization-unit hint."""
    return list(_UNIT_DESIGNS.get(unit or "user", ("user_level", "switchback")))
