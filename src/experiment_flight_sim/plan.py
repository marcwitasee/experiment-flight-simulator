"""Plan step: the model proposes designs and failure modes; code validates.

Same division of labor as intake and Recommend: the model decides which designs
to simulate and which failure modes apply. Plain code validates every choice,
removes impossible ones (unknown names, infeasible designs, placeholder
designs), keeps the no-failure reference column, and falls back to the
deterministic facts-to-designs rules in ``intake.plan_designs`` when the call
fails or returns invalid output.

The planner does not set simulation settings or pick intensities: block length
is tested by the switchback block sweep (1/2/3/7 days), and every failure mode
in the plan is swept over its fixed intensity range automatically.

No Streamlit imports here: the benchmark scorer calls ``plan(values, nexus, log)``
headlessly.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from experiment_flight_sim.intake import (
    JSON_RESPONSE_FORMAT,
    SWITCHBACK_MAX_GROUPS,
    extract_json,
    plan_designs,
)
from experiment_flight_sim.simulation import (
    DESIGNS,
    GRID_FAILURES,
    is_simulated,
)
from experiment_flight_sim.sweeps import FAILURE_SWEEPS

# Roomy cap: routed reasoning models can spend the whole budget on hidden
# reasoning before the JSON (seen live: Plan cut off at 4,096 completion
# tokens returned no JSON and fell back to the deterministic plan).
PLAN_MAX_TOKENS = 8192


def _was_cut_off(response: Any, max_tokens: int) -> bool:
    """True when the reply stopped at the token cap (reasoning models)."""
    if getattr(response, "finish_reason", None) == "length":
        return True
    completion = getattr(response, "completion_tokens", None)
    return completion is not None and completion >= max_tokens

# Failures the Plan step may choose: the grid failures plus srm (P4: some
# treated users never receive the change — eligibility, app versions, bugs).
PLAN_FAILURES: tuple[str, ...] = ("none", "spillover", "srm", "peeking", "carryover")
# Failures that can be swept over an intensity range.
SWEEPABLE: tuple[str, ...] = tuple(f for f in PLAN_FAILURES if f in FAILURE_SWEEPS)

PLAN_SYSTEM_PROMPT = """You are the Plan step of an experiment-design simulator.
You are given facts about an experiment collected by the intake chat. Decide
which designs to simulate and which failure modes apply.

The library is FIXED. Use only these names; never invent designs or failures.

Designs:
- "user_level": individual users are split 50/50. Only feasible when the change
  can be assigned per user (target_level == "user").
- "switchback": whole groups alternate treatment over time. Needs n_groups >= 2
  and at most 50 groups (it is for a handful of whole regions).
  Do not pick it when teammates share an account or friends are tied to each
  other (shared_account, social_ties). Its block length is tested separately
  (1, 2, 3 and 7-day blocks), not chosen by you.
- "geo": whole groups are assigned to treatment or control once. Only usable
  when listed as available.
- "cuped": user-level with a pre-period covariate adjustment (past behavior
  predicts future behavior, so it gives more power at the same sample size).
  Only usable when the user has pre-period data on the SAME users
  (facts.pre_period_data is true) AND the change can be assigned per user
  (target_level == "user"). If the user never mentioned past data on the same
  users, do not choose cuped. It is a power booster only: it does not fix
  interference, and it does not fix srm (sample ratio mismatch) — when some
  treated users never get the change, cuped only hides part of the damage.
  Never choose it for those reasons.

Failure modes (the grid):
- "none": no failure. ALWAYS include it as the reference column that bias is
  measured against. It is not a risk scenario.
- "spillover": treated units leak part of the effect to control units that
  share a resource (couriers, drivers, inventory, capacity, a location).
- "srm": sample ratio mismatch — some treated users never receive the change
  (app versions, eligibility rules, bugs). Include it when not everyone who is
  randomized can actually get the change.
- "peeking": someone reads the results before the test ends and may stop at the
  first win.
- "carryover": the effect lingers after treatment stops (promos, loyalty,
  habits, pricing).

Reason beyond what the user said explicitly. Finding risks the user did not
mention is the point of this tool: absence of a mention is NOT absence of a
risk. Apply the failure modes whenever the context makes them plausible:
- shared couriers, drivers, inventory, capacity, sellers or a physical location
  -> spillover;
- anyone reading results mid-flight (a manager checking a dashboard, a
  stop-as-soon-as-significant plan) -> peeking;
- habit-forming, promo, loyalty or pricing changes -> carryover;
- some treated users might not get the change (old app versions, eligibility
  rules, broken logging) -> srm.

For every failure mode you leave out, give a reason based on the context that
shows why it does not apply here. Never give "the user didn't mention it" as
the reason.

You do not set simulation settings or pick intensities: every failure mode you
include is swept over its fixed intensity range automatically.

Write "rationale" and "notes" in plain words for a non-statistician. Never
mention payload field names (no "facts.", "pre_period_data", "target_level",
"n_groups", "available"/"unavailable", "null", "true"/"false"). Refer to
designs by plain names: split people, take turns by group (switchback), split
whole groups (geo), CUPED (using past behavior). Give the real-world reason
(e.g. "no past data on the same users was mentioned", "the change can only be
made for a whole city").

Return ONLY a JSON object with these keys:
- "designs": list of design names from the library
- "failures": list of failure names from the grid (always include "none")
- "rationale": object with:
  - "designs": short string explaining the design choices
  - "failures_included": object mapping each included failure mode (except
    "none") to a short reason
  - "failures_left_out": object mapping each grid failure mode you left out
    (except "none") to a short reason grounded in the context
- "notes": list of short user-facing caveats or assumptions

No markdown, no explanation — JSON only."""


@dataclass(frozen=True)
class Plan:
    """Validated plan for one confirmed intake."""

    designs: list[str]
    failures: list[str]
    preferred_design: str | None
    sweeps: list[str] = field(default_factory=list)
    rationale: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    source: str = "model"  # "model" or "fallback"
    fallback_reason: str | None = None


def _facts(values: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "business_type",
        "change",
        "metric",
        "metric_unit",
        "metric_type",
        "baseline",
        "baseline_period",
        "minimum_effect_pct",
        "interference",
        "interference_note",
        "pre_period_data",
        "target_level",
        "n_users",
        "n_groups",
        "group_size",
        "group_label",
        "duration_days",
    )
    return {k: values.get(k) for k in keys if k in values}


def build_messages(values: Mapping[str, Any]) -> list[dict[str, str]]:
    """System prompt plus a JSON payload of the intake facts and the library."""
    payload = {
        "facts": _facts(values),
        "designs": [
            {
                "name": d,
                # CUPED needs pre-period data on the same users.
                "available": bool(is_simulated(d, "none"))
                and (d != "cuped" or values.get("pre_period_data") is True),
            }
            for d in DESIGNS
        ],
        "failures": list(PLAN_FAILURES),
        "swept_automatically": {
            failure: {
                "param": FAILURE_SWEEPS[failure][0],
                "values": list(FAILURE_SWEEPS[failure][1]),
            }
            for failure in SWEEPABLE
        },
    }
    return [
        {"role": "system", "content": PLAN_SYSTEM_PROMPT},
        {"role": "user", "content": json.dumps(payload, indent=2, default=str)},
    ]


def _clean_names(raw: Any, kind: str) -> list[str]:
    if not isinstance(raw, list):
        raise ValueError(f"{kind} must be a list")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"{kind} entries must be strings, got {item!r}")
        name = item.strip()
        if name and name not in out:
            out.append(name)
    return out


def _fallback(values: Mapping[str, Any], reason: str) -> Plan:
    base = plan_designs(values)
    failures = list(GRID_FAILURES)
    return Plan(
        designs=list(base.designs),
        failures=failures,
        preferred_design=base.preferred_design,
        sweeps=[f for f in SWEEPABLE if f in failures],
        rationale={},
        notes=list(base.notes),
        source="fallback",
        fallback_reason=reason,
    )


def parse_plan(payload: Any, values: Mapping[str, Any]) -> Plan:
    """Validate one model plan; remove impossible choices only."""
    if not isinstance(payload, Mapping):
        raise ValueError("plan payload must be a JSON object")

    designs = _clean_names(payload.get("designs"), "designs")
    failures = _clean_names(payload.get("failures"), "failures")
    unknown_designs = [d for d in designs if d not in DESIGNS]
    unknown_failures = [f for f in failures if f not in PLAN_FAILURES]
    if unknown_designs:
        raise ValueError(f"unknown design(s): {unknown_designs}")
    if unknown_failures:
        raise ValueError(f"unknown failure mode(s): {unknown_failures}")

    days = int(values.get("duration_days") or 28)
    n_groups = int(values.get("n_groups") or 1)
    target = values.get("target_level") or "user"
    raw_interference = values.get("interference")
    if isinstance(raw_interference, str):
        raw_interference = [raw_interference]
    shared = {str(v) for v in (raw_interference or [])}

    notes = _clean_notes(payload.get("notes"))
    rationale = _clean_rationale(payload.get("rationale"))
    if payload.get("settings"):
        notes.append("Ignored planner settings: the planner does not set simulation settings.")
    if payload.get("sweeps"):
        notes.append("Ignored planner sweeps: every included failure mode is swept automatically.")

    # Designs: remove impossible ones, keep the model's order.
    feasible: list[str] = []
    for design in designs:
        if not is_simulated(design, "none"):
            notes.append(f"Removed {design}: not simulated yet.")
            continue
        if design in ("user_level", "cuped") and target != "user":
            # CUPED is a user-level split, so it has user_level's feasibility.
            notes.append(
                f"Removed {design}: the change can't be assigned per user in this setup."
            )
            continue
        if design == "cuped" and values.get("pre_period_data") is not True:
            notes.append(
                "Removed cuped: no pre-period data on the same users was mentioned."
            )
            continue
        if design == "switchback":
            if n_groups < 2 or days < 2:
                notes.append(
                    "Removed switchback: it needs at least 2 groups and at least 2 days."
                )
                continue
            if "shared_account" in shared or "social_ties" in shared:
                notes.append(
                    "Removed switchback: teammates on one account or friends tied to "
                    "each other cannot take turns by group."
                )
                continue
            if n_groups > SWITCHBACK_MAX_GROUPS:
                notes.append(
                    "Removed switchback: it is for a handful of whole groups "
                    f"(more than {SWITCHBACK_MAX_GROUPS} groups is too many)."
                )
                continue
        feasible.append(design)
    if not feasible:
        return _fallback(values, "no feasible designs in model plan")

    # Failures: grid order, with "none" as the no-failure reference column.
    # Nothing is forced in beyond that reference: the planner decides which
    # risks apply.
    chosen = set(failures)
    if "none" not in chosen:
        chosen.add("none")
        notes.append("Added none as the no-failure reference column.")
    ordered_failures = [f for f in PLAN_FAILURES if f in chosen]

    # Every included failure mode that has an intensity range is swept.
    sweeps = [f for f in SWEEPABLE if f in ordered_failures]

    preferred = "user_level" if "user_level" in feasible else None
    return Plan(
        designs=feasible,
        failures=ordered_failures,
        preferred_design=preferred,
        sweeps=sweeps,
        rationale=rationale,
        notes=notes,
        source="model",
    )


# Deterministic safety net for model-written rationale/notes: the prompt asks
# for plain words, but when the model still leaks payload keys or raw design
# ids, rewrite the most common ones into user-facing phrasing.
_PLAIN_WORD_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # "cuped is not simulated because it is unavailable and ..." -> "cuped was
    # left out because ..."
    (
        re.compile(
            r"\b(?:is|are)\s+not\s+simulated\s+because\s+(?:it|they)\s+(?:is|are)\s+"
            r"(?:marked\s+)?unavailable\s+and\b",
            re.I,
        ),
        "was left out because",
    ),
    (
        re.compile(
            r"\b(?:is|are)\s+not\s+simulated\s+because\s+(?:it|they)\s+(?:is|are)\s+"
            r"(?:marked\s+)?unavailable\b",
            re.I,
        ),
        "was left out because it can't be used here",
    ),
    # pre_period_data gate in plain words.
    (
        re.compile(
            r"\bpre_period_data\s*(?:is|are|==|=|:)\s*true\b",
            re.I,
        ),
        "past data on the same users was mentioned",
    ),
    (
        re.compile(
            r"\bpre_period_data\s*(?:is|are|==|=|:)\s*"
            r"(?:null|none|false|not\s+true|not\s+set|missing)\b",
            re.I,
        ),
        "no past data on the same users was mentioned",
    ),
    (re.compile(r"\bpre_period_data\b", re.I), "past data on the same users"),
    # "available" / "unavailable" for a design.
    (
        re.compile(r"\b(?:is|are)\s+(?:marked\s+|listed\s+as\s+)?unavailable\b", re.I),
        "can't be used here",
    ),
    (re.compile(r"\bunavailable\b", re.I), "can't be used here"),
    (re.compile(r"\btarget_level\b"), "the level the change can be assigned at"),
    (re.compile(r"\bn_groups\b"), "number of groups"),
    # Raw design ids as standalone words.
    (re.compile(r"\buser_level\b"), "user-level split"),
    (re.compile(r"\bcuped\b", re.I), "CUPED"),
)


def _plain_reason(text: str) -> str:
    """Rewrite common internal leaks in model-written text; never empties it."""
    if not isinstance(text, str):
        return ""
    original = text.strip()
    if not original:
        return ""
    try:
        cleaned = re.sub(r"\bfacts\.", "", original)
        for pattern, replacement in _PLAIN_WORD_RULES:
            cleaned = pattern.sub(replacement, cleaned)
        cleaned = " ".join(cleaned.split())
        return cleaned or original
    except Exception:  # noqa: BLE001 - safety net must never crash a plan
        return original


def _clip(text: str, limit: int) -> str:
    """Shorten ``text`` to at most ``limit`` characters at a word boundary.

    A hard character cut left the page showing half a word ("which are t");
    cut at the last space before the limit and add an ellipsis instead.
    """
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:—-") + "…"


def _clean_reason_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str) and value.strip():
            out[key.strip()] = _clip(_plain_reason(value), 400)
    return out


def _clean_rationale(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    designs = raw.get("designs")
    if isinstance(designs, str) and designs.strip():
        out["designs"] = _clip(_plain_reason(designs), 700)
    included = _clean_reason_map(raw.get("failures_included"))
    left_out = _clean_reason_map(raw.get("failures_left_out"))
    if included:
        out["failures_included"] = included
    if left_out:
        out["failures_left_out"] = left_out
    return out


def _clean_notes(raw: Any) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            text = _clip(_plain_reason(item), 400)
            if text and text not in out:
                out.append(text)
        if len(out) >= 8:
            break
    return out


def plan(values: Mapping[str, Any], nexus: Any = None, log: Any = None) -> Plan:
    """Ask the model for a plan; validate it; fall back to the deterministic rules."""
    if nexus is None:
        return _fallback(values, "no model available")
    try:
        messages = build_messages(values)
        response = nexus.complete(
            messages,
            log=log,
            step="Plan",
            response_format=JSON_RESPONSE_FORMAT,
            max_tokens=PLAN_MAX_TOKENS,
            temperature=0.0,
        )
        if _was_cut_off(response, PLAN_MAX_TOKENS):
            # Retry once with double the budget, like intake_turn.
            response = nexus.complete(
                messages,
                log=log,
                step="Plan",
                response_format=JSON_RESPONSE_FORMAT,
                max_tokens=PLAN_MAX_TOKENS * 2,
                temperature=0.0,
            )
        return parse_plan(extract_json(response.text), values)
    except Exception as exc:  # noqa: BLE001 - fall back rather than break the app
        return _fallback(values, f"{type(exc).__name__}: {exc}")
