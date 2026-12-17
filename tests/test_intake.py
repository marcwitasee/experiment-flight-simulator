"""Tests for the LLM-driven intake schema, session state, and spec mapping."""

from types import SimpleNamespace

import pytest

from experiment_flight_sim.intake import (
    INTAKE_MAX_TOKENS,
    INTAKE_RETRY_NOTE,
    IntakeSession,
    describe_baseline,
    extract_json,
    fallback_question,
    intake_turn,
    parse_extraction,
    parse_intake_response,
    to_daily,
    to_simulation_spec,
    to_test_length,
    unit_to_designs,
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
    "experiment_unit": "user",
    "n_units": 50_000,
    "n_clusters": 20,
    "units_per_cluster": 2_500,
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
        "experiment_unit": "geo clusters",
        "n_units": "50,000",
        "n_clusters": "20",
        "units_per_cluster": "2,500",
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
    assert parsed["experiment_unit"] == "region"
    assert parsed["n_units"] == 50_000
    assert parsed["n_clusters"] == 20
    assert parsed["units_per_cluster"] == 2_500
    assert parsed["duration_days"] == 28
    assert "known_risks" not in parsed
    assert "made_up_field" not in parsed


def test_parse_extraction_normalizes_metric_types_and_units():
    assert parse_extraction({"metric_type": "percentage"})["metric_type"] == "binary"
    assert parse_extraction({"metric_type": "revenue"})["metric_type"] == "amount"
    assert parse_extraction({"experiment_unit": "account"})["experiment_unit"] == "account"
    assert parse_extraction({"experiment_unit": "Individual users"})["experiment_unit"] == "user"
    assert parse_extraction({"experiment_unit": "time window"})["experiment_unit"] == "window"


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
        "n_units": "lots",
        "experiment_unit": "vibes",
        "metric_type": "weird",
    })
    assert parsed == {}


def test_parse_intake_response_splits_fields_declined_conflicts_and_reply():
    result = parse_intake_response({
        "fields": {"metric": "orders", "baseline": 0.8},
        "declined": ["n_units", "made_up_field"],
        "conflicts": [],
        "reply": "What is the smallest lift?",
        "ready": False,
    })
    assert result["fields"] == {"metric": "orders", "baseline": 0.8}
    assert result["declined"] == ["n_units"]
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
        "experiment_unit",
        "n_units",
        "n_clusters",
        "units_per_cluster",
        "duration_days",
    ]
    assert not session.complete()
    assert fallback_question(session.pending()[0]).startswith("What kind of business")

    session.update({"fields": FULL_FIELDS})
    assert session.complete()
    assert session.complete()
    assert session.pending() == []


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
        "experiment_unit": "user",
        "n_clusters": 20,
        "units_per_cluster": 2_500,
        "duration_days": 28,
    }, "declined": ["n_units"]})
    assert session.complete()
    assert session.complete()
    assert session.defaults_used() == ["n_units"]
    assert session.values()["n_units"] == 50_000


def test_declined_field_is_replaced_if_later_extracted():
    session = IntakeSession()
    session.update({"fields": {}, "declined": ["n_units"]})
    assert "n_units" in session.declined
    session.update({"fields": {"n_units": 10_000}})
    assert "n_units" not in session.declined
    assert session.extracted["n_units"] == 10_000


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
    assert values["n_units"] == 50_000
    assert values["experiment_unit"] == "user"
    assert session.defaults_used() == [
        "business_type",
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
        "experiment_unit": "user",
        "n_units": 80_000,
        "n_clusters": 25,
        "units_per_cluster": 3_200,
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
    text = describe_baseline(0.10, "month", 21, "binary")
    assert text == "10.0% per month means about 7.1% over your 21-day test"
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


def test_to_simulation_spec_maps_region_experiment_unit():
    spec = to_simulation_spec({
        **FULL_FIELDS,
        "experiment_unit": "region",
        "n_units": 20,
        "n_clusters": 20,
        "units_per_cluster": 2_500,
    })
    assert spec["n_regions"] == 20
    assert spec["n_users"] == 50_000


# Spec keys required by docs/interface-contract.md (block_days and metric_type
# are optional). The build plan's Agent-layer rule is "Spec JSON has every
# required field".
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


def test_unit_to_designs():
    assert unit_to_designs("region") == ["geo", "switchback"]
    assert unit_to_designs("account") == ["geo", "switchback"]
    assert unit_to_designs("user") == ["user_level", "switchback"]
    assert unit_to_designs(None) == ["user_level", "switchback"]
