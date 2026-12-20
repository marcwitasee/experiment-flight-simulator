"""Tests for the LLM-driven intake schema, session state, and spec mapping."""

import json
from types import SimpleNamespace

import pytest

from experiment_flight_sim.intake import (
    DEFAULT_RISK_LEVEL,
    GLOBAL_NOTE,
    INTAKE_MAX_TOKENS,
    INTAKE_RETRY_NOTE,
    INTAKE_SYSTEM_PROMPT,
    NEED_GROUPS_NOTE,
    RISK_KEYS,
    RISK_LEVELS,
    SOCIAL_NOTE,
    UNKNOWN_NOTE,
    IntakeSession,
    describe_baseline,
    extract_json,
    fallback_question,
    intake_messages,
    intake_turn,
    n_users_note,
    parse_extraction,
    parse_intake_response,
    parse_risk_ratings,
    plan_designs,
    to_daily,
    to_simulation_spec,
    to_test_length,
)

FULL_FIELDS = {
    "business_type": "e-commerce",
    "change": "new checkout button",
    "metric": "orders",
    "metric_unit": "orders per user per week",
    "metric_type": "count",
    "baseline": 0.8,
    "baseline_period": "week",
    "minimum_effect_pct": 3,
    "interference": ["none"],
    "target_level": "user",
    "n_users": 50_000,
    "duration_days": 28,
}


def test_extract_json_handles_fenced_output():
    text = '```json\n{"change": "free delivery", "baseline": 0.8}\n```'
    assert extract_json(text) == {"change": "free delivery", "baseline": 0.8}


def test_extract_json_falls_back_to_braces():
    text = 'Sure! Here it is: {"metric": "orders"} hope that helps'
    assert extract_json(text)["metric"] == "orders"


def test_extract_json_raises_on_garbage():
    with pytest.raises(ValueError, match="no JSON"):
        extract_json("I could not produce JSON.")


def test_parse_extraction_validates_and_coerces():
    payload = {
        "business_type": " e-commerce ",
        "change": " free delivery vs $2.99 ",
        "metric": " orders ",
        "metric_unit": " orders per user per week ",
        "metric_type": "Counts",
        "baseline": "0.8",
        "baseline_period": "weekly",
        "minimum_effect_pct": "3%",
        "interference": ["shared supply", "Couriers"],
        "interference_note": "couriers shared per city",
        "target_level": "region",
        "n_users": "50,000",
        "n_groups": "20",
        "group_size": "2,500",
        "group_label": "city",
        "duration_days": 28.4,
        "known_risks": "shared couriers",
        "made_up_field": "should be dropped",
    }
    parsed = parse_extraction(payload)

    assert parsed["business_type"] == "e-commerce"
    assert parsed["change"] == "free delivery vs $2.99"
    assert parsed["metric"] == "orders"
    assert parsed["metric_unit"] == "orders per user per week"
    assert parsed["metric_type"] == "count"
    assert parsed["baseline"] == 0.8
    assert parsed["baseline_period"] == "week"
    assert parsed["minimum_effect_pct"] == 3.0
    assert parsed["interference"] == ["shared_supply"]
    assert parsed["interference_note"] == "couriers shared per city"
    assert parsed["target_level"] == "location"
    assert parsed["n_users"] == 50_000
    assert parsed["n_groups"] == 20
    assert parsed["group_size"] == 2_500
    assert parsed["group_label"] == "city"
    assert parsed["duration_days"] == 28
    assert "known_risks" not in parsed
    assert "made_up_field" not in parsed


def test_parse_extraction_normalizes_metric_types_and_units():
    assert parse_extraction({"metric_type": "percentage"})["metric_type"] == "binary"
    assert parse_extraction({"metric_type": "revenue"})["metric_type"] == "amount"
    assert parse_extraction({"interference": "none"})["interference"] == ["none"]
    assert parse_extraction({"interference": ["friends"]})["interference"] == ["social_ties"]
    assert parse_extraction({"interference": ["couriers", "none"]})["interference"] == [
        "shared_supply"
    ]
    assert parse_extraction({"target_level": "company"})["target_level"] == "account"
    assert parse_extraction({"target_level": "store"})["target_level"] == "location"
    assert parse_extraction({"target_level": "everyone at once"})["target_level"] == "everyone"
    assert parse_extraction({"target_level": "Individual users"})["target_level"] == "user"


def test_parse_extraction_normalizes_baseline_period_and_binary_share():
    assert parse_extraction({"baseline_period": "two weeks"})["baseline_period"] == "two_weeks"
    assert parse_extraction({"baseline_period": "monthly"})["baseline_period"] == "month"
    assert parse_extraction({"baseline_period": "annual"})["baseline_period"] == "year"
    assert parse_extraction({"metric_type": "binary", "baseline": 0.10})["baseline"] == 0.10
    # Tolerate a percent given as "10" for a binary metric.
    assert parse_extraction({"metric_type": "binary", "baseline": 10})["baseline"] == 0.10
    assert "baseline" not in parse_extraction({"metric_type": "binary", "baseline": 120})


def test_parse_extraction_drops_invalid_values():
    parsed = parse_extraction({
        "baseline": -1,
        "n_users": "lots",
        "interference": "vibes",
        "target_level": "vibes",
        "metric_type": "weird",
    })
    assert parsed == {}


def test_parse_intake_response_splits_fields_declined_conflicts_and_reply():
    result = parse_intake_response({
        "fields": {"metric": "orders", "baseline": 0.8},
        "declined": ["n_groups", "made_up_field"],
        "conflicts": [],
        "reply": "What is the smallest lift?",
        "ready": False,
    })
    assert result["fields"] == {"metric": "orders", "baseline": 0.8}
    assert result["declined"] == ["n_groups"]
    assert result["reply"] == "What is the smallest lift?"
    assert result["ready"] is False


def test_parse_intake_response_does_not_overwrite_a_conflicting_field():
    result = parse_intake_response({
        "fields": {"metric": "orders", "baseline": 0.8},
        "conflicts": [{
            "field": "metric",
            "previous": "sales revenue",
            "new": "orders",
            "question": "You mentioned sales revenue — should the metric be orders?",
        }],
        "reply": "Should the metric be orders or sales revenue?",
    })
    assert "metric" not in result["fields"]
    assert result["fields"]["baseline"] == 0.8
    assert result["conflicts"][0]["previous"] == "sales revenue"


def test_conflict_without_a_previous_value_is_ignored():
    result = parse_intake_response({
        "fields": {"baseline": 0.8, "metric_unit": "orders per user per week"},
        "conflicts": [{
            "field": "baseline",
            "previous": None,
            "new": "0.8 orders per user per week",
        }],
        "reply": "Thanks.",
    })
    assert result["fields"]["baseline"] == 0.8
    assert result["conflicts"] == []


def test_session_ignores_conflict_for_a_field_never_extracted():
    session = IntakeSession()
    session.update({
        "fields": {"baseline": 0.8},
        "conflicts": [{
            "field": "baseline",
            "previous": "something else",
            "new": "0.8",
        }],
    })
    assert session.extracted["baseline"] == 0.8
    assert session.conflicts == []


def test_session_pending_order_and_completion():
    session = IntakeSession()
    assert session.pending() == [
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
    ]
    assert not session.complete()
    assert fallback_question(session.pending()[0]).startswith("What kind of business")

    session.update({"fields": FULL_FIELDS})
    assert session.complete()
    assert session.complete()
    assert session.pending() == []
    assert session.ready is False  # no "ready" flag in the result yet

    session.update({"fields": {}, "ready": True})
    assert session.ready is True
    session.update({"fields": {}, "ready": False})
    assert session.ready is False  # per turn: the latest flag wins


def test_declined_fields_resolve_the_interview_with_defaults():
    session = IntakeSession()
    session.update({"fields": {
        "business_type": "retail",
        "change": "new banner",
        "metric": "orders",
        "metric_unit": "orders per user per week",
        "metric_type": "count",
        "baseline": 1.3,
        "baseline_period": "week",
        "minimum_effect_pct": 10,
        "interference": ["none"],
        "target_level": "user",
        "duration_days": 28,
    }, "declined": ["n_users"]})
    assert session.complete()
    assert session.complete()
    assert session.defaults_used() == ["n_users"]
    assert session.values()["n_users"] == 50_000


def test_declined_field_is_replaced_if_later_extracted():
    session = IntakeSession()
    session.update({"fields": {}, "declined": ["n_users"]})
    assert "n_users" in session.declined
    session.update({"fields": {"n_users": 10_000}})
    assert "n_users" not in session.declined
    assert session.extracted["n_users"] == 10_000


def test_conflicts_stay_until_the_field_is_resolved():
    session = IntakeSession()
    session.update({"fields": {"metric": "sales revenue"}})
    session.update({
        "fields": {"baseline": 0.8},
        "conflicts": [{"field": "metric", "previous": "sales revenue", "new": "orders"}],
    })
    assert session.extracted["metric"] == "sales revenue"
    assert session.conflicts[0]["field"] == "metric"

    session.update({"fields": {"metric": "orders"}})
    assert session.extracted["metric"] == "orders"
    assert session.conflicts == []


class _FakeNexus:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def complete(self, messages, *, log=None, step="agent", response_format=None, **kwargs):
        self.calls.append((messages, response_format))
        return SimpleNamespace(text=self._replies.pop(0))


def test_intake_turn_asks_for_json_and_retries_prose_once():
    fake = _FakeNexus([
        "Sure, I can help!",
        '{"fields": {"baseline": 0.8}, "reply": "Thanks!", "ready": false}',
    ])
    result = intake_turn(
        fake, [{"role": "user", "content": "0.8 orders"}], IntakeSession()
    )
    assert result["fields"] == {"baseline": 0.8}
    assert result["reply"] == "Thanks!"
    assert len(fake.calls) == 2
    assert all(fmt == {"type": "json_object"} for _, fmt in fake.calls)
    assert "Current state" in fake.calls[0][0][0]["content"]


class _BudgetFakeNexus:
    """Fake that returns (text, finish_reason) replies and records max_tokens."""

    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = []

    def complete(self, messages, *, max_tokens=None, **kwargs):
        self.calls.append({"messages": messages, "max_tokens": max_tokens})
        text, finish = self._replies.pop(0)
        return SimpleNamespace(text=text, finish_reason=finish)


def test_intake_turn_retries_truncated_reply_with_double_budget():
    # A reasoning model spent the whole budget on hidden reasoning: empty
    # content, finish_reason "length". The retry must not just repeat the cap.
    fake = _BudgetFakeNexus([
        ("", "length"),
        ('{"fields": {"baseline": 0.08}, "reply": "Got it", "ready": false}', "stop"),
    ])
    chat = [{"role": "user", "content": "8% convert per month"}]
    result = intake_turn(fake, chat, IntakeSession())
    assert result["fields"] == {"baseline": 0.08}
    first, second = fake.calls
    assert first["max_tokens"] == INTAKE_MAX_TOKENS
    assert second["max_tokens"] == 2 * INTAKE_MAX_TOKENS
    # Truncation is not a prose problem: resend the same messages, no note.
    assert second["messages"] == first["messages"]


def test_intake_turn_prose_retry_keeps_budget_and_adds_note():
    fake = _BudgetFakeNexus([
        ("Sure, happy to help!", "stop"),
        ('{"fields": {"baseline": 0.8}, "reply": "Thanks", "ready": false}', "stop"),
    ])
    intake_turn(fake, [{"role": "user", "content": "0.8 orders"}], IntakeSession())
    first, second = fake.calls
    assert second["max_tokens"] == INTAKE_MAX_TOKENS
    assert second["messages"][-1]["content"] == INTAKE_RETRY_NOTE


def test_intake_turn_raises_after_two_prose_replies():
    fake = _FakeNexus(["nope", "still not json"])
    with pytest.raises(ValueError):
        intake_turn(fake, [{"role": "user", "content": "0.8 orders"}], IntakeSession())


def test_values_fills_defaults():
    session = IntakeSession()
    session.update({"fields": {"change": "free delivery", "metric": "orders"}})
    values = session.values()
    assert values["baseline"] == 0.8
    assert values["baseline_period"] == "week"
    assert values["n_users"] == 50_000
    assert values["n_groups"] == 1
    assert values["interference"] == ["unknown"]
    assert values["target_level"] == "user"
    assert session.defaults_used() == [
        "business_type",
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
    ]


def test_to_simulation_spec_mapping():
    spec = to_simulation_spec({
        "business_type": "retail",
        "metric": "orders",
        "metric_unit": "orders per user per week",
        "metric_type": "count",
        "baseline": 1.4,
        "baseline_period": "week",
        "minimum_effect_pct": 2.5,
        "interference": ["none"],
        "target_level": "user",
        "n_users": 80_000,
        "n_groups": 25,
        "group_label": "city",
        "duration_days": 21,
    })
    assert spec["n_users"] == 80_000
    assert spec["n_regions"] == 25
    assert spec["days"] == 21
    assert spec["baseline"] == pytest.approx(1.4 / 7.0)  # per unit per day
    assert spec["true_effect"] == pytest.approx(0.025)
    assert spec["metric_type"] == "count"


def test_to_daily_count_and_test_length():
    daily = to_daily(0.8, 7, "count")
    assert daily == pytest.approx(0.8 / 7.0)
    assert to_test_length(daily, 21, "count") == pytest.approx(2.4)
    assert to_daily(0.8, 1, "count") == pytest.approx(0.8)  # daily unchanged


def test_to_daily_binary_and_test_length():
    daily = to_daily(0.10, 30, "binary")
    assert daily == pytest.approx(1 - 0.9 ** (1 / 30))
    assert to_test_length(daily, 21, "binary") == pytest.approx(0.0711, abs=1e-4)
    assert to_daily(0.05, 1, "binary") == pytest.approx(0.05)  # daily unchanged


def test_to_daily_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        to_daily(0.5, 0, "count")
    with pytest.raises(ValueError):
        to_daily(0.5, -7, "count")
    with pytest.raises(ValueError):
        to_daily(1.2, 30, "binary")
    with pytest.raises(ValueError):
        to_daily(-0.1, 30, "binary")
    with pytest.raises(ValueError):
        to_daily(0.5, 7, "weird")


def test_describe_baseline_converts_to_test_length():
    # #15: yes/no metrics say what "at least once" comes to.
    text = describe_baseline(0.10, "month", 21, "binary")
    assert text == "10.0% each month, so about 7.1% at least once over your 21-day test"
    whole = describe_baseline(0.20, "week", 14, "binary")
    assert whole == "20.0% each week, so about 36.0% at least once over 2 weeks"
    single = describe_baseline(0.20, "day", 1, "binary")
    assert single == "20.0% each day, so about 20.0% at least once over 1 day"
    count_text = describe_baseline(0.8, "week", 21, "count")
    assert "0.8 per week" in count_text and "2.40" in count_text


def test_to_simulation_spec_converts_baseline_by_period():
    monthly = to_simulation_spec({
        **FULL_FIELDS,
        "baseline": 5.0,
        "baseline_period": "month",
        "metric_type": "count",
    })
    assert monthly["baseline"] == pytest.approx(5.0 / 30.0)

    daily = to_simulation_spec({
        **FULL_FIELDS,
        "baseline": 2.0,
        "baseline_period": "day",
        "metric_type": "count",
    })
    assert daily["baseline"] == pytest.approx(2.0)


def test_to_simulation_spec_converts_binary_baseline_to_daily():
    spec = to_simulation_spec({
        **FULL_FIELDS,
        "metric": "upgrade rate",
        "metric_unit": "% of active users",
        "metric_type": "binary",
        "baseline": 0.10,
        "baseline_period": "month",
    })
    assert spec["baseline"] == pytest.approx(to_daily(0.10, 30, "binary"))
    assert spec["metric_type"] == "binary"


def test_to_simulation_spec_maps_groups_to_regions():
    spec = to_simulation_spec({
        **FULL_FIELDS,
        "n_users": 50_000,
        "n_groups": 20,
    })
    assert spec["n_regions"] == 20
    assert spec["n_users"] == 50_000
    no_groups = to_simulation_spec({**FULL_FIELDS, "n_groups": 1})
    assert no_groups["n_regions"] == 1


# Spec keys required by docs/interface-contract.md (block_days and metric_type
# are optional; pre_days is optional but has a default in SIMULATION_DEFAULTS,
# so to_simulation_spec always emits it). The build plan's Agent-layer rule is
# "Spec JSON has every required field".
CONTRACT_SPEC_KEYS = (
    "n_users",
    "n_regions",
    "days",
    "baseline",
    "true_effect",
    "split",
    "spillover_leak",
    "srm_loss",
    "peek_daily",
    "novelty_mult",
    "novelty_half_life",
    "carryover",
    "pre_days",
)


def test_default_intake_spec_has_every_required_key():
    # A fresh session has extracted nothing: every value comes from defaults.
    spec = to_simulation_spec(IntakeSession().values())

    missing = [key for key in CONTRACT_SPEC_KEYS if key not in spec]
    assert missing == []
    assert all(spec[key] is not None for key in CONTRACT_SPEC_KEYS)
    assert spec["metric_type"] == "count"


def test_spec_has_every_required_key_with_partial_extraction():
    session = IntakeSession()
    session.update({"fields": {"change": "free delivery", "metric": "orders"}})
    spec = to_simulation_spec(session.values())

    missing = [key for key in CONTRACT_SPEC_KEYS if key not in spec]
    assert missing == []
    assert spec["n_users"] == 50_000  # defaulted, still present
    assert spec["true_effect"] == pytest.approx(0.03)


def _plan(**overrides):
    values = {
        "interference": ["none"],
        "target_level": "user",
        "n_users": 50_000,
        "n_groups": 20,
        "group_label": "city",
        "duration_days": 28,
    }
    values.update(overrides)
    return plan_designs(values)


def test_plan_nothing_shared_user_target_is_user_level_only():
    plan = _plan(interference=["none"], target_level="user")
    assert plan.designs == ["user_level"]
    assert plan.preferred_design == "user_level"
    assert plan.notes == []


def test_plan_shared_supply_user_target_adds_switchback_and_geo():
    plan = _plan(interference=["shared_supply"])
    assert plan.designs == ["user_level", "switchback", "geo"]  # geo is simulated now
    assert plan.preferred_design == "user_level"


def test_plan_shared_account_has_no_switchback():
    plan = _plan(interference=["shared_account"], n_groups=1_200, group_label="company")
    assert plan.designs == ["user_level", "geo"]
    assert "switchback" not in plan.designs
    assert plan.preferred_design == "user_level"


def test_plan_social_ties_no_switchback_and_approx_note():
    friends = _plan(interference=["social_ties"], n_groups=12, group_label="friend group")
    assert friends.designs == ["user_level"]
    assert SOCIAL_NOTE in friends.notes
    schools = _plan(interference=["social_ties"], n_groups=40, group_label="schools")
    assert schools.designs == ["user_level", "geo"]  # geo fits a real grouping


def test_plan_location_target_has_no_user_level():
    plan = _plan(interference=["none"], target_level="location", n_groups=6,
                 group_label="restaurant")
    assert "user_level" not in plan.designs
    assert plan.designs == ["switchback", "geo"]
    assert plan.preferred_design is None


def test_plan_everyone_with_one_group_has_no_runnable_design():
    plan = _plan(target_level="everyone", n_groups=1)
    assert plan.designs == []
    assert plan.preferred_design is None
    assert GLOBAL_NOTE in plan.notes


def test_plan_everyone_with_groups_offers_switchback():
    plan = _plan(target_level="everyone", n_groups=20, interference=["shared_supply"])
    assert plan.designs == ["switchback", "geo"]
    assert "user_level" not in plan.designs
    assert plan.preferred_design is None


def test_plan_unknown_interference_is_conservative():
    plan = _plan(interference=["unknown"])
    assert plan.designs == ["user_level", "switchback", "geo"]
    assert plan.preferred_design == "user_level"
    assert UNKNOWN_NOTE in plan.notes


def test_declined_interference_is_unknown_never_none():
    session = IntakeSession()
    fields = {k: v for k, v in FULL_FIELDS.items() if k != "interference"}
    session.update({
        "fields": fields,
        "declined": ["interference", "n_groups", "group_label"],
    })
    assert session.complete()
    assert "interference" in session.defaults_used()
    assert session.values()["interference"] == ["unknown"]
    plan = plan_designs(session.values())
    assert plan.designs == ["user_level"]
    assert UNKNOWN_NOTE in plan.notes
    assert NEED_GROUPS_NOTE in plan.notes
    assert plan.preferred_design == "user_level"


def test_group_fields_required_only_when_needed():
    plain = IntakeSession()
    plain.update({"fields": FULL_FIELDS})
    assert plain.complete()
    shared = IntakeSession()
    shared.update({"fields": {**FULL_FIELDS, "interference": ["shared_supply"]}})
    assert shared.pending() == ["n_groups", "group_label"]
    shared.update({"fields": {"n_groups": 20, "group_label": "city"}})
    assert shared.complete()


def test_session_flags_inconsistent_user_group_counts():
    session = IntakeSession()
    session.update({"fields": {
        **FULL_FIELDS,
        "interference": ["shared_supply"],
        "n_groups": 20,
        "group_size": 500,
        "group_label": "city",
    }})
    assert "group_size" not in session.extracted
    assert session.conflicts and session.conflicts[0]["field"] == "group_size"

    consistent = IntakeSession()
    consistent.update({"fields": {
        **FULL_FIELDS,
        "interference": ["shared_supply"],
        "n_groups": 20,
        "group_size": 2_500,
        "group_label": "city",
    }})
    assert consistent.extracted["group_size"] == 2_500
    assert consistent.conflicts == []


def test_count_conflict_clears_when_user_fixes_another_count():
    base = {**FULL_FIELDS, "interference": ["shared_supply"], "n_groups": 20,
            "group_label": "city"}
    session = IntakeSession()
    session.update({"fields": {**base, "group_size": 4_000}})
    assert session.conflicts and session.conflicts[0]["field"] == "group_size"
    question = session.conflicts[0]["question"]
    assert "50,000 users across 20 cities is about 2,500 per city" in question
    assert "4,000" in question
    assert "n_users" not in question
    # User fixes n_users instead of re-sending group_size: the stale conflict clears.
    session.update({"fields": {"n_users": 80_000}})
    assert session.conflicts == []
    assert "group_size" not in session.extracted
    # Re-sending a consistent group_size clears it too.
    session2 = IntakeSession()
    session2.update({"fields": {**base, "group_size": 4_000}})
    session2.update({"fields": {"group_size": 2_500}})
    assert session2.conflicts == []
    assert session2.extracted["group_size"] == 2_500


def test_unknown_values_for_interference_and_target_become_declined():
    for value in (["unknown"], "not sure", ["don't know"]):
        result = parse_intake_response({
            "fields": {"interference": value, "target_level": "not sure", "metric": "orders"},
            "declined": [],
            "conflicts": [],
            "reply": "What is shared?",
            "ready": False,
        })
        assert "interference" not in result["fields"]
        assert "target_level" not in result["fields"]
        assert "interference" in result["declined"]
        assert "target_level" in result["declined"]
        assert result["fields"]["metric"] == "orders"


def test_intake_prompt_names_all_targeting_levels_finest_first():
    prompt = " ".join(INTAKE_SYSTEM_PROMPT.split())
    assert (
        "each customer/user individually, each account/team, each "
        "city/store/region, only everyone at once" in prompt
    )
    assert "Record the finest level the user says is possible" in prompt
    assert (
        "If the user says \"city by city\", check whether individual customers "
        "could be split too" in prompt
    )


VALID_RATINGS = {
    "spillover": {"level": "high", "why": "couriers are shared within a city"},
    "peeking": {"level": "medium", "why": "a manager checks the dashboard daily"},
    "carryover": {"level": "none", "why": "the banner is removed after the test"},
    "srm": {"level": "low", "why": "old app versions may miss the change"},
}


def test_parse_risk_ratings_keeps_valid_entries_and_normalizes():
    parsed = parse_risk_ratings({
        "Spillover": {"level": "HIGH", "why": "  couriers are shared\nwithin a city. "},
        "peeking": "medium",
        "carry_over": {"level": "none", "why": ""},
        "sample ratio mismatch": {"level": "low", "reason": "old app versions"},
    })
    assert parsed == {
        "spillover": {"level": "high", "why": "couriers are shared within a city"},
        "peeking": {"level": "medium", "why": ""},
        "carryover": {"level": "none", "why": ""},
        "srm": {"level": "low", "why": "old app versions"},
    }


def test_parse_risk_ratings_drops_unknown_keys_and_bad_levels():
    parsed = parse_risk_ratings({
        "spillover": {"level": "high", "why": "shared drivers"},
        "peeking": {"level": "very high", "why": "dashboard"},
        "carryover": {"why": "no level given"},
        "srm": {"level": "unknown"},
        "novelty": {"level": "high", "why": "not a crash-test risk"},
        "made_up": "high",
        "srm2": 0.5,
    })
    assert parsed == {"spillover": {"level": "high", "why": "shared drivers"}}
    assert parse_risk_ratings(None) == {}
    assert parse_risk_ratings("high") == {}
    assert parse_risk_ratings(["spillover"]) == {}


def test_parse_risk_ratings_trims_why_to_one_short_line():
    long_why = "the manager and the whole growth team look at the dashboard " * 3
    parsed = parse_risk_ratings({"peeking": {"level": "high", "why": long_why}})
    why = parsed["peeking"]["why"]
    assert "\n" not in why
    assert why.endswith("…")
    assert len(why) <= 80
    assert not why[:-1].endswith(" ")


def test_parse_intake_response_includes_risk_ratings():
    result = parse_intake_response({
        "fields": {"metric": "orders"},
        "reply": "What is the smallest lift?",
        "risk_ratings": {
            "spillover": {"level": "high", "why": "couriers are shared within a city"},
            "peeking": {"level": "bogus", "why": "dropped"},
        },
    })
    assert result["risk_ratings"] == {
        "spillover": {"level": "high", "why": "couriers are shared within a city"},
    }
    assert parse_intake_response({"fields": {}})["risk_ratings"] == {}


def test_session_risk_ratings_carry_across_turns_and_refine():
    session = IntakeSession()
    session.update({
        "fields": {},
        "risk_ratings": {
            "spillover": {"level": "high", "why": "couriers are shared within a city"},
            "peeking": {"level": "low", "why": "results checked once a week"},
        },
    })
    assert set(session.risk_ratings) == {"spillover", "peeking"}

    # Next turn refines one risk and adds another; spillover is untouched.
    session.update({
        "fields": {},
        "risk_ratings": {
            "peeking": {"level": "medium", "why": "a manager checks the dashboard daily"},
            "srm": {"level": "low", "why": "old app versions may miss the change"},
        },
    })
    assert session.risk_ratings["spillover"] == {
        "level": "high",
        "why": "couriers are shared within a city",
    }
    assert session.risk_ratings["peeking"] == {
        "level": "medium",
        "why": "a manager checks the dashboard daily",
    }
    assert session.risk_ratings["srm"]["level"] == "low"

    # An invalid later value is dropped; the previous valid rating stays.
    session.update({"fields": {}, "risk_ratings": {"srm": {"level": "catastrophic"}}})
    assert session.risk_ratings["srm"]["level"] == "low"


def test_session_risk_rating_falls_back_to_conservative_low():
    session = IntakeSession()
    assert RISK_KEYS == ("spillover", "peeking", "carryover", "srm")
    assert RISK_LEVELS == ("none", "low", "medium", "high")
    assert DEFAULT_RISK_LEVEL == "low"
    for risk in RISK_KEYS:
        assert session.risk_rating(risk) == {"level": "low", "why": ""}
    session.update({"fields": {}, "risk_ratings": VALID_RATINGS})
    rating = session.risk_rating("spillover")
    assert rating == VALID_RATINGS["spillover"]
    rating["level"] = "mutated"
    assert session.risk_ratings["spillover"]["level"] == "high"  # returned copy
    with pytest.raises(ValueError):
        session.risk_rating("novelty")


def test_risk_ratings_never_reach_values_or_the_simulation_spec():
    session = IntakeSession()
    session.update({"fields": FULL_FIELDS, "risk_ratings": VALID_RATINGS})
    values = session.values()
    assert "risk_ratings" not in values
    assert not any(key in values for key in RISK_KEYS)
    spec = to_simulation_spec(values)
    assert "risk_ratings" not in spec
    # Exactly the contract keys (+ metric_type): no rating values leak in.
    # ("carryover" in the spec is the simulation intensity, not a rating.)
    assert set(spec) - {"metric_type"} == set(CONTRACT_SPEC_KEYS)
    assert spec["carryover"] == 0.50
    assert "couriers are shared" not in str(spec)


def test_missing_or_declined_risk_ratings_never_block_intake():
    without = IntakeSession()
    without.update({"fields": FULL_FIELDS})
    assert without.complete()
    assert without.pending() == []
    assert without.risk_ratings == {}

    declined = IntakeSession()
    declined.update({"fields": FULL_FIELDS, "declined": ["risk_ratings"]})
    assert declined.complete()
    assert "risk_ratings" not in declined.declined
    assert "risk_ratings" not in declined.pending()
    assert "risk_ratings" not in declined.defaults_used()

    # Ratings on a complete session do not change pending/complete either.
    rated = IntakeSession()
    rated.update({"fields": FULL_FIELDS, "risk_ratings": VALID_RATINGS})
    assert rated.complete()
    assert rated.pending() == []
    assert rated.defaults_used() == without.defaults_used()


def test_intake_messages_state_carries_risk_ratings_for_refinement():
    session = IntakeSession()
    session.update({"fields": {}, "risk_ratings": VALID_RATINGS})
    messages = intake_messages([{"role": "user", "content": "hi"}], session)
    marker = "Current state (do not re-ask fields already extracted): "
    state = messages[0]["content"].split(marker, 1)[1]
    assert '"risk_ratings"' in state
    assert "couriers are shared within a city" in state


def test_intake_turn_returns_risk_ratings():
    fake = _FakeNexus([
        '{"fields": {"metric": "orders"}, "reply": "What is the smallest lift?",'
        ' "risk_ratings": {"spillover": {"level": "high", "why": "shared couriers"}}}'
    ])
    # The user's own words name a shared resource, so HIGH spillover stands.
    chat = [{"role": "user", "content": "our couriers are shared across areas"}]
    result = intake_turn(fake, chat, IntakeSession())
    assert result["risk_ratings"] == {
        "spillover": {
            "level": "high",
            "why": "shared couriers",
            "evidence": ["our couriers are shared across areas"],
        }
    }


def test_intake_prompt_has_risk_rating_rules():
    prompt = " ".join(INTAKE_SYSTEM_PROMPT.split())
    assert '"risk_ratings"' in prompt
    for risk in RISK_KEYS:
        assert f'"{risk}"' in prompt
    for level in RISK_LEVELS:
        assert f'"{level}"' in prompt
    assert "NEVER ask the user to rate a risk" in prompt
    assert "couriers are shared within a city" in prompt
    assert "a manager checks the dashboard daily" in prompt
    assert "Absence of a mention is NOT absence of a risk" in prompt
    assert 'When the facts say nothing either way, use "low"' in prompt
    assert "Keep each \"why\" to one short plain phrase" in prompt


def test_intake_prompt_counts_people_not_events():
    prompt = " ".join(INTAKE_SYSTEM_PROMPT.split())
    assert "n_users counts people/customers who could be assigned to an arm, never events" in prompt
    assert "(transactions, orders, visits, sessions)" in prompt
    assert "Never compute or derive a count yourself" in prompt
    assert "do not multiply rates by days, stores or users" in prompt
    assert "ask how many unique customers that is, or record n_users in declined" in prompt
    # A customer count in another unit is kept with its basis, not declined (S8).
    assert '"n_users_basis"' in prompt
    assert "store that stated number in n_users and set n_users_basis to that period" in prompt
    assert (
        "ask one follow-up: about how many unique customers is that over the whole test?"
        in prompt
    )
    assert "Never decline or omit n_users while the user has stated a customer count" in prompt


def test_parse_extraction_normalizes_n_users_basis():
    assert parse_extraction({"n_users": 1800, "n_users_basis": "per day"}) == {
        "n_users": 1800,
        "n_users_basis": "day",
    }
    assert parse_extraction({"n_users_basis": "weekly"}) == {"n_users_basis": "week"}
    assert parse_extraction({"n_users_basis": "total"}) == {"n_users_basis": "total"}
    assert parse_extraction({"n_users_basis": "whole test"}) == {"n_users_basis": "total"}
    assert parse_extraction({"n_users_basis": "a while"}) == {}


def test_s8_daily_customer_count_is_kept_not_defaulted():
    """S8 regression: "1,800 customers a day" must not fall back to 50,000.

    The S8 user gave a per-day customer count and said they don't track unique
    customers; intake declined n_users and the app silently ran with the
    50,000 default (100% power). The per-day count is now kept with its basis
    and explained on the confirm card.
    """
    session = IntakeSession()
    turns = [
        {
            "fields": {
                "business_type": "restaurants",
                "change": "5% price increase on main dishes",
                "metric": "revenue per day",
                "metric_unit": "USD per restaurant per day",
                "metric_type": "amount",
                "baseline_period": "day",
                "n_groups": 6,
                "group_label": "restaurant",
                "group_size": 300,
                "duration_days": 28,
            },
            "declined": [],
            "conflicts": [],
            "reply": "What is the current average revenue per restaurant per day?",
            "ready": False,
        },
        {
            "fields": {
                "target_level": "location",
                "n_users": 1800,
                "n_users_basis": "day",
            },
            "declined": [],
            "conflicts": [],
            "reply": "About how many unique customers is that over the whole test?",
            "ready": False,
        },
        {
            "fields": {"minimum_effect_pct": 3.0},
            "declined": ["baseline", "interference"],
            "conflicts": [],
            "reply": "Confirm the setup below.",
            "ready": True,
        },
    ]
    for turn in turns:
        session.update(turn)

    assert session.complete()
    assert session.conflicts == []
    assert "n_users" not in session.defaults_used()
    values = session.values()
    assert values["n_users"] == 1800
    assert values["n_users_basis"] == "day"

    spec = to_simulation_spec(values)
    assert spec["n_users"] == 1800  # not the 50,000 default
    assert spec["n_regions"] == 6

    note = n_users_note(values, defaulted=session.defaults_used())
    assert note is not None
    assert "1,800 customers per day" in note
    assert "fewest it could be" in note
    assert "50,400" in note  # 1,800 x 28 days if everyone is a different person


def test_s8_declined_n_users_gets_a_loud_default_note():
    """Backstop: if the model still declines n_users, the default is never silent."""
    fields = {
        key: value
        for key, value in FULL_FIELDS.items()
        if key != "n_users"
    }
    session = IntakeSession()
    session.update({
        "fields": {
            **fields,
            "interference": ["shared_location"],
            "target_level": "location",
            "n_groups": 6,
            "group_label": "restaurant",
        },
        "declined": ["n_users"],
        "conflicts": [],
        "reply": "Confirm the setup below.",
        "ready": True,
    })
    assert session.complete()
    assert "n_users" in session.defaults_used()
    values = session.values()
    assert values["n_users"] == 50_000  # the placeholder is still the default
    note = n_users_note(values, defaulted=session.defaults_used())
    assert note is not None
    assert "50,000 is a placeholder" in note
    assert "depends directly on this number" in note


def test_a_fresh_total_count_resets_the_basis():
    session = IntakeSession()
    session.update({"fields": {"n_users": 1800, "n_users_basis": "day"}})
    assert session.values()["n_users_basis"] == "day"
    # A later plain total replaces the per-day figure and its basis.
    session.update({"fields": {"n_users": 20_000}})
    assert session.values()["n_users"] == 20_000
    assert session.values()["n_users_basis"] == "total"
    assert n_users_note(session.values(), defaulted=session.defaults_used()) is None


def test_count_check_skipped_when_the_count_is_per_period():
    # 300 customers a day per restaurant is not a headcount, so the
    # n_groups x group_size product rule must not reject it as a conflict.
    session = IntakeSession()
    session.update({"fields": {
        **FULL_FIELDS,
        "interference": ["shared_location"],
        "target_level": "location",
        "n_groups": 6,
        "group_size": 300,
        "group_label": "restaurant",
        "n_users": 300,
        "n_users_basis": "day",
    }})
    assert session.conflicts == []
    assert session.extracted["n_users"] == 300
    assert session.extracted["n_users_basis"] == "day"
    assert n_users_note(session.values()) is not None


def test_pre_period_data_is_parsed_and_optional():
    """CUPED needs pre-period data on the same users: a factual, optional field."""
    assert parse_extraction({"pre_period_data": True}) == {"pre_period_data": True}
    assert parse_extraction({"pre_period_data": "yes"}) == {"pre_period_data": True}
    assert parse_extraction({"pre_period_data": "no"}) == {"pre_period_data": False}
    assert parse_extraction({"pre_period_data": "maybe"}) == {}
    session = IntakeSession()
    assert session.values()["pre_period_data"] is None
    session.update({"fields": {"pre_period_data": True}})
    assert session.values()["pre_period_data"] is True
    prompt = " ".join(INTAKE_SYSTEM_PROMPT.split())
    assert '"pre_period_data"' in prompt
    assert "Never ask a separate question for this" in prompt


def test_plan_designs_caps_switchback_groups():
    from experiment_flight_sim.intake import SWITCHBACK_MAX_GROUPS, TOO_MANY_GROUPS_NOTE

    kept = _plan(interference=["shared_supply"], n_groups=SWITCHBACK_MAX_GROUPS)
    assert "switchback" in kept.designs
    capped = _plan(interference=["shared_supply"], n_groups=SWITCHBACK_MAX_GROUPS + 1)
    assert "switchback" not in capped.designs
    assert capped.designs == ["user_level", "geo"]
    assert TOO_MANY_GROUPS_NOTE in capped.notes
    everyone = _plan(interference=["shared_supply"], target_level="everyone", n_groups=1_200)
    assert everyone.designs == ["geo"]
    assert TOO_MANY_GROUPS_NOTE in everyone.notes


# ------------------------------------------- spillover rating gate (#24)

def _spillover_high_reply(**extra_fields):
    """A model reply that rates spillover HIGH with invented evidence.

    The fields the model wrote itself (interference, interference_note,
    shared_resource) claim a shared resource; the user's messages must not.
    """
    payload = {
        "fields": {
            "metric": "orders",
            "interference": ["shared_supply"],
            "interference_note": "customers share store capacity and inventory",
            "shared_resource": "capacity",
            **extra_fields,
        },
        "reply": "What is the smallest lift worth detecting?",
        "risk_ratings": {
            "spillover": {
                "level": "high",
                "why": "customers share store capacity and inventory",
            }
        },
    }
    return json.dumps(payload)


NO_SHARING_CHAT = [
    {
        "role": "user",
        "content": (
            "We sell coffee beans online. About 20,000 customers order about "
            "twice a month. We want to test a new subscription box."
        ),
    }
]


def test_spillover_high_needs_sharing_in_the_users_own_words():
    """#24: the model may not invent a shared resource. A HIGH spillover
    rating from a request that never named one is downgraded to medium, even
    when the model's own fields (interference, interference_note,
    shared_resource) claim sharing — those are not evidence."""
    fake = _FakeNexus([_spillover_high_reply()])
    result = intake_turn(fake, NO_SHARING_CHAT, IntakeSession())
    assert result["risk_ratings"]["spillover"] == {
        "level": "medium",
        "why": "no shared or limited resource was mentioned",
    }
    # And the session stores the downgraded rating.
    session = IntakeSession()
    session.update(result)
    assert session.risk_rating("spillover")["level"] == "medium"


def test_spillover_high_stands_when_the_users_words_name_sharing():
    fake = _FakeNexus([_spillover_high_reply()])
    chat = [
        {
            "role": "user",
            "content": (
                "We run a marketplace. Our delivery drivers are shared across "
                "neighborhoods, so customers compete for the same drivers."
            ),
        }
    ]
    result = intake_turn(fake, chat, IntakeSession())
    assert result["risk_ratings"]["spillover"]["level"] == "high"


def test_spillover_high_checks_all_user_messages_not_just_the_last():
    """The evidence may be in an earlier message: only the latest turn is in
    play here, but a later message that says nothing about sharing must not
    erase an earlier one that did."""
    fake = _FakeNexus([_spillover_high_reply()])
    chat = [
        NO_SHARING_CHAT[0],
        {"role": "assistant", "content": "Got it — what is the baseline?"},
        {
            "role": "user",
            "content": (
                "About 2 orders per customer per month. Also, our support "
                "staff are shared across all storefronts."
            ),
        },
    ]
    result = intake_turn(fake, chat, IntakeSession())
    assert result["risk_ratings"]["spillover"]["level"] == "high"

    # Without that earlier sharing message, the same HIGH rating is downgraded.
    fake = _FakeNexus([_spillover_high_reply()])
    chat_no_sharing = [
        NO_SHARING_CHAT[0],
        {"role": "assistant", "content": "Got it — what is the baseline?"},
        {"role": "user", "content": "About 2 orders per customer per month."},
    ]
    result = intake_turn(fake, chat_no_sharing, IntakeSession())
    assert result["risk_ratings"]["spillover"]["level"] == "medium"


def test_lower_spillover_ratings_pass_through_untouched():
    """Only HIGH is gated: low/medium/none ratings are the model's call."""
    for level in ("low", "medium", "none"):
        payload = {
            "fields": {"metric": "orders"},
            "reply": "What is the smallest lift?",
            "risk_ratings": {
                "spillover": {"level": level, "why": "nothing is shared"}
            },
        }
        fake = _FakeNexus([json.dumps(payload)])
        result = intake_turn(fake, NO_SHARING_CHAT, IntakeSession())
        assert result["risk_ratings"]["spillover"]["level"] == level


def test_intake_prompt_gates_the_high_spillover_rating():
    prompt = " ".join(INTAKE_SYSTEM_PROMPT.split())
    assert "Rate it high ONLY when the user's own words name" in prompt
    assert "Never invent a shared resource the user did not mention" in prompt


# ------------------------------------------- spillover clamp evidence (#24)
def _high_spillover():
    return {
        "spillover": {"level": "high", "why": "the model thinks drivers are shared"},
        "peeking": {"level": "low", "why": ""},
    }


@pytest.mark.parametrize(
    "user_text, expected_snippet",
    [
        ("Riders compete for the same drivers in each city.", "compete for the same drivers"),
        (
            "Customers share couriers and restaurant capacity.",
            "Customers share couriers and restaurant capacity",
        ),
        ("Our warehouse staff and stock are limited across stores.", "warehouse staff"),
        ("Users in the same company collaborate a lot.", "collaborate a lot"),
        ("People work together on the same team accounts.", "work together"),
    ],
)
def test_high_spillover_kept_only_when_user_names_a_shared_resource(
    user_text, expected_snippet
):
    from experiment_flight_sim.intake import clamp_spillover_rating, sharing_evidence

    evidence = sharing_evidence(user_text)
    assert evidence and any(expected_snippet in item for item in evidence)
    kept = clamp_spillover_rating(_high_spillover(), user_text=user_text)
    assert kept["spillover"]["level"] == "high"
    assert kept["spillover"]["evidence"] == evidence


@pytest.mark.parametrize(
    "user_text",
    [
        "Nothing is shared — customers don't affect each other.",
        "Customers don't share drivers.",
        "We have no shared stock or inventory.",
        "There is no limited capacity here.",
        "Customers never compete for staff.",
        "We don't work together or collaborate.",
        "Each customer is independent.",
        "",
    ],
)
def test_high_spillover_downgraded_without_positive_sharing_evidence(user_text):
    from experiment_flight_sim.intake import (
        SPILLOVER_DOWNGRADED_WHY,
        clamp_spillover_rating,
        sharing_evidence,
    )

    assert sharing_evidence(user_text) == []
    clamped = clamp_spillover_rating(_high_spillover(), user_text=user_text)
    assert clamped["spillover"]["level"] == "medium"
    assert clamped["spillover"]["why"] == SPILLOVER_DOWNGRADED_WHY


def test_spillover_clamp_ignores_model_written_notes_and_keeps_other_ratings():
    from experiment_flight_sim.intake import clamp_spillover_rating

    ratings = _high_spillover()
    ratings["interference_note"] = "customers share drivers"  # not user words
    clamped = clamp_spillover_rating(
        ratings, user_text="Customers don't affect each other."
    )
    assert clamped["spillover"]["level"] == "medium"
    assert clamped["peeking"] == ratings["peeking"]
