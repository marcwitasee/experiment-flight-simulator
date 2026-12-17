"""Offline tests for the Recommend step (no network, fake OpenAI-style client)."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from experiment_flight_sim import RoutingLog
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.recommend import (
    Recommendation,
    build_messages,
    fallback_recommendation,
    parse_recommendation,
    recommend,
)

SPEC = {"days": 28, "true_effect": 0.03, "n_users": 50_000}


def _results() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "design": "user_level",
                "failure": "none",
                "bias_pct": 0.5,
                "false_positive_rate": 0.05,
                "power": 0.8,
                "ci_coverage": 0.95,
            },
            {
                "design": "user_level",
                "failure": "spillover",
                "bias_pct": 70.0,
                "false_positive_rate": 0.05,
                "power": 0.2,
                "ci_coverage": 0.4,
            },
            {
                "design": "switchback",
                "failure": "none",
                "bias_pct": 1.0,
                "false_positive_rate": 0.05,
                "power": 0.75,
                "ci_coverage": 0.95,
            },
            {
                "design": "switchback",
                "failure": "spillover",
                "bias_pct": 2.0,
                "false_positive_rate": 0.05,
                "power": 0.7,
                "ci_coverage": 0.94,
            },
        ]
    )


class _FakeResponse:
    model = "strong-model"
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=40, total_tokens=140)

    def __init__(self, content: str) -> None:
        self.choices = [SimpleNamespace(message=SimpleNamespace(content=content))]


def _fake_nexus(content: str) -> NexusClient:
    def _create(**kwargs):
        return _FakeResponse(content)

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
    )
    return NexusClient("fw-test", client=client)


def test_build_messages_includes_results_and_preferred_design():
    messages = build_messages(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        preferred_design="user_level",
    )

    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    payload = json.loads(messages[1]["content"])
    assert payload["preferred_design"] == "user_level"
    assert payload["designs_evaluated"] == ["user_level", "switchback"]
    assert len(payload["results"]) == 4
    assert payload["results"][0]["design"] == "user_level"


def test_build_messages_includes_experiment_context():
    messages = build_messages(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        context={
            "business_type": "B2B SaaS",
            "metric_unit": "upgrades per account per month",
            "experiment_unit": "account",
        },
    )
    payload = json.loads(messages[1]["content"])
    assert payload["experiment_context"]["business_type"] == "B2B SaaS"
    assert payload["experiment_context"]["experiment_unit"] == "account"


def test_parse_recommendation_accepts_valid_payload():
    parsed = parse_recommendation(
        {
            "recommended_design": "switchback",
            "recommendation": "Run a switchback for 28 days.",
            "remaining_risks": ["carryover"],
        },
        ["user_level", "switchback"],
    )

    assert parsed["recommended_design"] == "switchback"
    assert parsed["remaining_risks"] == ["carryover"]


def test_parse_recommendation_rejects_unknown_design():
    with pytest.raises(ValueError, match="recommended_design"):
        parse_recommendation(
            {"recommended_design": "geo", "recommendation": "Use geo."},
            ["user_level", "switchback"],
        )


def test_recommend_uses_model_json_and_logs_step():
    content = json.dumps(
        {
            "recommended_design": "switchback",
            "recommendation": "Run a switchback for 28 days; carryover remains a risk.",
            "remaining_risks": ["carryover"],
        }
    )
    log = RoutingLog()
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        nexus=_fake_nexus(content), log=log, preferred_design="user_level",
    )

    assert rec.source == "model"
    assert rec.design == "switchback"
    assert "28 days" in rec.text
    assert rec.remaining_risks == ["carryover"]
    assert len(log) == 1
    assert log.records[0].step == "Recommend"
    assert log.records[0].model == "strong-model"


def test_recommend_falls_back_without_nexus():
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
    )

    assert rec.source == "fallback"
    assert rec.design == "switchback"


def test_recommend_falls_back_on_bad_model_output():
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        nexus=_fake_nexus("not json at all"),
    )

    assert rec.source == "fallback"
    assert rec.design == "switchback"
    assert "ValueError" in (rec.fallback_reason or "")


def test_recommend_falls_back_on_unknown_design():
    content = json.dumps(
        {"recommended_design": "geo", "recommendation": "x", "remaining_risks": []}
    )
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        nexus=_fake_nexus(content),
    )

    assert rec.source == "fallback"
    assert rec.design == "switchback"


def test_fallback_recommendation_names_design_and_risks():
    rec = fallback_recommendation(SPEC, _results())

    assert isinstance(rec, Recommendation)
    assert rec.design == "switchback"
    assert "Switchback" in rec.text
    assert "28-day" in rec.text
    assert rec.remaining_risks == []


def test_fallback_reports_remaining_risks_for_chosen_design():
    results = _results()
    # Make switchback fail under spillover so it is the chosen design but risky.
    results.loc[
        (results["design"] == "switchback") & (results["failure"] == "spillover"),
        "bias_pct",
    ] = 40.0
    results.loc[
        (results["design"] == "user_level") & (results["failure"] == "spillover"),
        "bias_pct",
    ] = 50.0

    rec = fallback_recommendation(SPEC, results)

    assert rec.design == "switchback"
    assert rec.remaining_risks == ["spillover"]
    assert "Spillover" in rec.text


def test_build_messages_includes_sweep_summary():
    messages = build_messages(
        SPEC,
        ["user_level", "switchback"],
        ["spillover"],
        _results(),
        sweep_summary=[
            {
                "design": "user_level",
                "failure": "spillover",
                "param": "spillover_leak",
                "intensities": [0.1, 0.3],
                "breaks_at": 0.1,
                "reasons": ["bias"],
            }
        ],
    )
    payload = json.loads(messages[1]["content"])
    assert payload["sweep_summary"][0]["breaks_at"] == 0.1


def test_recommend_prompt_explains_sweep_labels():
    messages = build_messages(
        SPEC, ["user_level"], ["peeking"], _results(), sweep_summary=None
    )
    prompt = " ".join(messages[0]["content"].split())
    assert "number of looks" not in prompt  # sanity
    assert "2 looks" in prompt
    assert "never \"2 peeks per day\"" in prompt
    assert "block_days is the length of one block in days" in prompt


def test_recommend_prompt_has_rules_and_plain_language_style():
    prompt = " ".join(
        build_messages(SPEC, ["user_level"], ["peeking"], _results())[0]["content"].split()
    )
    for rule in ("R0.", "R3.", "R4.", "R7.", "R8.", "R10.", "R11.", "R12."):
        assert rule in prompt
    assert "R6." not in prompt and "R9." not in prompt
    assert 'Do NOT use the words "bias", "coverage", "false-positive rate"' in prompt
    assert "underestimate the lift by about a quarter" in prompt
    assert "you'd see a fake win about 1 time in 7" in prompt
    assert "alternate whole cities week by week" in prompt
    assert "recommended_design" in prompt
