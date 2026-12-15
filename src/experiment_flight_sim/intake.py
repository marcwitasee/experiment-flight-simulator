"""LLM intake: turn a plain-English experiment description into a spec.

Division of labor (per the build plan): the LLM extracts fields from the
conversation into a fixed JSON schema; plain code validates the JSON, decides
which fields are still missing, and picks the next question. The interview
keeps going until every required field is filled or the user says they cannot
provide it; those fields fall back to labelled defaults. The LLM never invents
schema, estimators, or questions.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

SIMULATION_DEFAULTS: dict[str, Any] = {
    "n_users": 50_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8,
    "true_effect": 0.03,
    "split": 0.5,
    "spillover_leak": 0.30,
    "srm_loss": 0.05,
    "peek_daily": 28,
    "novelty_mult": 3.0,
    "novelty_half_life": 5.0,
    "carryover": 0.50,
}

INTAKE_DEFAULTS: dict[str, Any] = {
    "baseline": 0.8,
    "minimum_effect_pct": 3.0,
    "traffic_users": 50_000,
    "duration_days": 28,
}

PARSE_SYSTEM_PROMPT = """You are the intake step of an experiment-design simulator.
Extract what the user has said about their experiment into JSON.

Return ONLY a single JSON object with these keys, using null for anything not stated:
- "change": string, the treatment being tested (e.g., "free delivery instead of a $2.99 fee")
- "metric": string, the primary metric (e.g., "orders per user per week")
- "baseline": number, the metric's current value (e.g., 0.8)
- "minimum_effect_pct": number, the smallest lift worth detecting, as a percent (3 means 3%)
- "traffic_users": integer, total users available for the test
- "duration_days": integer, planned test length in days
- "unit": "user", "region", or "window" — how randomization could happen
- "known_risks": list of short strings for risks mentioned
  (e.g., "shared couriers", "early stopping")
- "declined": list of field names (from the keys above) that the user explicitly
  said they don't know or cannot provide, e.g. ["traffic_users"]

Rules:
- Only use what the user said; never guess a number they did not give.
- If the user says they don't know or cannot provide a value, put that field
  name in "declined" and leave the field null.
- Record numbers exactly as the user stated them (do not convert units).
- No markdown, no explanation — JSON only."""


@dataclass(frozen=True)
class FieldDef:
    name: str
    question: str
    required: bool = True


FIELD_DEFS: tuple[FieldDef, ...] = (
    FieldDef(
        "change",
        "What change do you want to test? For example: free delivery instead of a $2.99 fee.",
    ),
    FieldDef(
        "metric",
        "What is the primary metric — the number that tells you the test worked?",
    ),
    FieldDef(
        "baseline",
        "What is that metric's value today? For example: 0.8 orders per user per week.",
    ),
    FieldDef(
        "minimum_effect_pct",
        "What is the smallest lift that would matter to you, in percent? For example: 3 for 3%.",
    ),
    FieldDef("traffic_users", "About how many users can be in the test?"),
    FieldDef("duration_days", "How long can the test run, in days?", required=False),
    FieldDef(
        "unit",
        "Do you have to randomize by user, by region, or by time window?",
        required=False,
    ),
    FieldDef(
        "known_risks",
        "Any risks you already worry about — shared capacity, interference, early stopping?",
        required=False,
    ),
)
REQUIRED_FIELDS = tuple(f.name for f in FIELD_DEFS if f.required)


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


def _normalize_unit(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None:
        return None
    lowered = text.lower()
    if "user" in lowered or "individual" in lowered:
        return "user"
    if "region" in lowered or "geo" in lowered or "cluster" in lowered:
        return "region"
    if "window" in lowered or "switchback" in lowered or "time" in lowered:
        return "window"
    return None


def _normalize_risks(value: Any) -> list[str] | None:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        return None
    risks = [r.strip() for r in items if isinstance(r, str) and r.strip()]
    return risks or None


def parse_extraction(payload: Any) -> dict[str, Any]:
    """Keep only known, valid fields from an LLM extraction payload."""
    if not isinstance(payload, Mapping):
        raise ValueError("extraction payload must be a JSON object")

    out: dict[str, Any] = {}
    if _clean_text(payload.get("change")):
        out["change"] = _clean_text(payload["change"])
    if _clean_text(payload.get("metric")):
        out["metric"] = _clean_text(payload["metric"])

    baseline = _to_number(payload.get("baseline"))
    if baseline is not None and baseline > 0:
        out["baseline"] = baseline

    effect = _to_number(payload.get("minimum_effect_pct"))
    if effect is not None and effect != 0:
        out["minimum_effect_pct"] = effect

    traffic = _to_number(payload.get("traffic_users"))
    if traffic is not None and traffic > 0:
        out["traffic_users"] = int(round(traffic))

    duration = _to_number(payload.get("duration_days"))
    if duration is not None and 1 <= duration <= 90:
        out["duration_days"] = int(round(duration))

    unit = _normalize_unit(payload.get("unit"))
    if unit:
        out["unit"] = unit

    risks = _normalize_risks(payload.get("known_risks"))
    if risks:
        out["known_risks"] = risks

    declined = payload.get("declined")
    if isinstance(declined, str):
        declined = [declined]
    if isinstance(declined, list):
        known = {f.name for f in FIELD_DEFS}
        clean = [
            name
            for name in declined
            if isinstance(name, str) and name in known and name not in out
        ]
        if clean:
            out["declined"] = list(dict.fromkeys(clean))

    return out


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


def parse_messages(chat: list[dict[str, str]]) -> list[dict[str, str]]:
    """Messages for the Parse call: system prompt plus the conversation."""
    return [{"role": "system", "content": PARSE_SYSTEM_PROMPT}, *chat]


PARSE_RETRY_NOTE = (
    "Your last reply was not valid JSON. Return ONLY the JSON object for the "
    "conversation so far — no prose."
)
JSON_RESPONSE_FORMAT = {"type": "json_object"}


def parse_turn(nexus: Any, chat: list[dict[str, str]], log: Any = None) -> dict[str, Any]:
    """Run the Parse model call for one chat turn and return the raw payload.

    Asks the model for a JSON object and retries once with a corrective note
    if the reply is not parseable JSON. Raises ValueError if both attempts fail.
    """
    messages = parse_messages(chat)
    response = nexus.complete(
        messages, log=log, step="Parse", response_format=JSON_RESPONSE_FORMAT
    )
    try:
        return extract_json(response.text)
    except ValueError:
        retry = [*messages, {"role": "user", "content": PARSE_RETRY_NOTE}]
        response = nexus.complete(
            retry, log=log, step="Parse", response_format=JSON_RESPONSE_FORMAT
        )
        return extract_json(response.text)


@dataclass
class IntakeSession:
    """State of one interview: extracted fields, declined fields, questions asked."""

    extracted: dict[str, Any] = field(default_factory=dict)
    declined: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)

    def update(self, payload: Any) -> None:
        """Merge a validated extraction into the session."""
        parsed = parse_extraction(payload)
        declined = parsed.pop("declined", [])
        self.extracted.update(parsed)
        for name in declined:
            if name not in self.extracted and name not in self.declined:
                self.declined.append(name)
        # A field that has since been extracted is no longer declined.
        self.declined = [n for n in self.declined if n not in self.extracted]

    def pending(self) -> list[str]:
        """Required fields still missing (neither extracted nor declined)."""
        return [
            n
            for n in REQUIRED_FIELDS
            if n not in self.extracted and n not in self.declined
        ]

    def complete(self) -> bool:
        return not self.pending()

    def ask_next(self) -> str | None:
        """Next question text, or None when every required field is resolved."""
        pending = self.pending()
        if not pending:
            return None
        for name in pending:
            if name not in self.asked:
                self.asked.append(name)
                return next(f.question for f in FIELD_DEFS if f.name == name)
        # The answer did not map to a field: ask the first pending one again.
        return next(f.question for f in FIELD_DEFS if f.name == pending[0])

    def questions_remaining(self) -> int:
        """Pending fields not asked yet (no side effects)."""
        return sum(1 for n in self.pending() if n not in self.asked)

    def can_confirm(self) -> bool:
        """True when the confirm card should show: every required field resolved."""
        return self.complete() and bool(self.extracted or self.declined)

    def values(self) -> dict[str, Any]:
        """Extracted fields with intake defaults filling any gaps."""
        merged = dict(INTAKE_DEFAULTS)
        merged.update(self.extracted)
        return merged

    def defaults_used(self) -> list[str]:
        """Required fields that will be filled from defaults, not the user."""
        return [n for n in REQUIRED_FIELDS if n not in self.extracted]


def to_simulation_spec(
    values: Mapping[str, Any], overrides: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Map intake values onto the run_simulation spec keys."""
    spec = dict(SIMULATION_DEFAULTS)
    spec["n_users"] = int(values["traffic_users"])
    spec["days"] = int(values.get("duration_days") or spec["days"])
    spec["baseline"] = float(values["baseline"])
    spec["true_effect"] = float(values["minimum_effect_pct"]) / 100.0
    if overrides:
        spec.update(overrides)
    return spec


_RISK_KEYWORDS: dict[str, tuple[str, ...]] = {
    "spillover": ("spillover", "interference", "shared", "cannibal", "capacity"),
    "srm": ("logging", "missing", "ratio mismatch"),
    "peeking": ("peek", "early", "stop"),
    "novelty": ("novelty", "fade", "decay"),
    "carryover": ("carryover", "carry over", "persist"),
}


def risks_to_failures(risks: list[str] | None) -> list[str]:
    """Map free-text risks onto failure modes; defaults if nothing matches."""
    if not risks:
        return ["none", "spillover", "peeking"]
    failures: list[str] = []
    for risk in risks:
        lowered = risk.lower()
        for failure, keywords in _RISK_KEYWORDS.items():
            if any(k in lowered for k in keywords):
                failures.append(failure)
                break
    if not failures:
        return ["none", "spillover", "peeking"]
    return ["none", *sorted(set(failures))]


_UNIT_DESIGNS: dict[str, tuple[str, ...]] = {
    "user": ("user_level", "switchback"),
    "region": ("geo", "switchback"),
    "window": ("switchback", "user_level"),
}


def unit_to_designs(unit: str | None) -> list[str]:
    """Candidate designs given a randomization-unit hint."""
    return list(_UNIT_DESIGNS.get(unit or "user", ("user_level", "switchback")))
