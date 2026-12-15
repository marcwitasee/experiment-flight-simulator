"""Tests for the intake schema, question picker, and spec mapping."""

import pytest

from experiment_flight_sim.intake import (
    MAX_QUESTIONS,
    IntakeSession,
    extract_json,
    parse_extraction,
    risks_to_failures,
    to_simulation_spec,
    unit_to_designs,
)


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
        "change": " free delivery vs $2.99 ",
        "metric": "orders per user per week",
        "baseline": "0.8",
        "minimum_effect_pct": "3%",
        "traffic_users": "50,000",
        "duration_days": 28.4,
        "unit": "geo clusters",
        "known_risks": "shared couriers",
        "made_up_field": "should be dropped",
    }
    parsed = parse_extraction(payload)

    assert parsed["change"] == "free delivery vs $2.99"
    assert parsed["baseline"] == 0.8
    assert parsed["minimum_effect_pct"] == 3.0
    assert parsed["traffic_users"] == 50_000
    assert parsed["duration_days"] == 28
    assert parsed["unit"] == "region"
    assert parsed["known_risks"] == ["shared couriers"]
    assert "made_up_field" not in parsed


def test_parse_extraction_drops_invalid_values():
    parsed = parse_extraction({"baseline": -1, "traffic_users": "lots", "unit": "vibes"})
    assert parsed == {}


def test_session_pending_order_and_questions():
    session = IntakeSession()
    assert session.pending() == ["change", "metric", "baseline",
                                 "minimum_effect_pct", "traffic_users"]

    session.update({"change": "free delivery"})
    assert session.pending()[0] == "metric"
    assert session.ask_next().startswith("What is the primary metric")
    assert session.questions_remaining() == 3


def test_session_stops_after_max_questions():
    session = IntakeSession()
    asked = [session.ask_next() for _ in range(MAX_QUESTIONS + 1)]
    assert asked[:MAX_QUESTIONS] and asked[MAX_QUESTIONS] is None
    assert session.questions_remaining() == 0
    assert session.can_confirm()  # exhausted → defaults, confirm card shows


def test_session_complete_then_confirm():
    session = IntakeSession()
    session.update({
        "change": "free delivery",
        "metric": "orders per user per week",
        "baseline": 0.8,
        "minimum_effect_pct": 3,
        "traffic_users": 50000,
    })
    assert session.complete()
    assert session.can_confirm()
    assert session.defaults_used() == []


def test_values_fills_defaults():
    session = IntakeSession()
    session.update({"change": "free delivery", "metric": "orders"})
    values = session.values()
    assert values["baseline"] == 0.8
    assert values["traffic_users"] == 50_000
    assert session.defaults_used() == ["baseline", "minimum_effect_pct",
                                       "traffic_users"]


def test_to_simulation_spec_mapping():
    spec = to_simulation_spec({
        "baseline": 1.2,
        "minimum_effect_pct": 2.5,
        "traffic_users": 80_000,
        "duration_days": 21,
    })
    assert spec["n_users"] == 80_000
    assert spec["days"] == 21
    assert spec["baseline"] == 1.2
    assert spec["true_effect"] == pytest.approx(0.025)
    assert spec["n_regions"] == 20  # untouched defaults survive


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


def test_spec_has_every_required_key_with_partial_extraction():
    session = IntakeSession()
    session.update({"change": "free delivery", "metric": "orders per user per week"})
    spec = to_simulation_spec(session.values())

    missing = [key for key in CONTRACT_SPEC_KEYS if key not in spec]
    assert missing == []
    assert spec["n_users"] == 50_000  # defaulted, still present
    assert spec["true_effect"] == pytest.approx(0.03)


def test_risks_to_failures_keyword_mapping():
    assert "spillover" in risks_to_failures(["shared couriers in a region"])
    assert "peeking" in risks_to_failures(["we always stop early"])
    assert risks_to_failures(None) == ["none", "spillover", "peeking"]
    assert risks_to_failures(["something unrelated"]) == ["none", "spillover", "peeking"]


def test_unit_to_designs():
    assert unit_to_designs("region") == ["geo", "switchback"]
    assert unit_to_designs("user") == ["user_level", "switchback"]
    assert unit_to_designs(None) == ["user_level", "switchback"]
