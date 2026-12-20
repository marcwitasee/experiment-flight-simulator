"""Offline tests for the Recommend step (no network, fake OpenAI-style client)."""

import json
import math
from types import SimpleNamespace

import pandas as pd
import pytest

from experiment_flight_sim import RoutingLog
from experiment_flight_sim.analytic import (
    needed_duration_weeks,
    smallest_detectable_effect,
    user_level_power,
)
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.recommend import (
    _JARGON,
    REVIEW_SYSTEM_PROMPT,
    Recommendation,
    ReviewResult,
    _outside_parentheses,
    build_guidance,
    build_messages,
    build_review_messages,
    card_rule_violations,
    choose_design,
    cuped_power_eligible,
    fallback_recommendation,
    parse_recommendation,
    parse_review,
    recommend,
    review_recommendation,
)
from experiment_flight_sim.summary import ICONS, SUMMARY_COLUMNS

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


VALID = {
    "recommended_design": "switchback",
    "title": "Take turns by city, switching every 7 days",
    "why": "Taking turns keeps the answer close to the real effect.",
    "do": [
        "alternate whole cities, switching every 7 days",
        "fix the end date in advance",
        "skip the first day after each switch",
    ],
    "check": "the split of city-days is close to 50/50",
    "remaining_risks": ["carryover"],
}


def test_parse_recommendation_accepts_valid_payload():
    parsed = parse_recommendation(VALID, ["user_level", "switchback"])

    assert parsed["recommended_design"] == "switchback"
    assert parsed["title"] == "Take turns by city, switching every 7 days"
    assert parsed["why"] == "Taking turns keeps the answer close to the real effect."
    assert parsed["do"] == [
        "alternate whole cities, switching every 7 days",
        "fix the end date in advance",
        "skip the first day after each switch",
    ]
    assert parsed["check"] == "the split of city-days is close to 50/50"
    assert parsed["remaining_risks"] == ["carryover"]


def test_parse_recommendation_rejects_unknown_design():
    with pytest.raises(ValueError, match="recommended_design"):
        parse_recommendation(
            {**VALID, "recommended_design": "geo"},
            ["user_level", "switchback"],
        )


def test_parse_recommendation_rejects_missing_fields():
    for key in ("title", "why", "check", "do"):
        payload = {k: v for k, v in VALID.items() if k != key}
        with pytest.raises(ValueError, match=key):
            parse_recommendation(payload, ["switchback"])
    with pytest.raises(ValueError, match="do"):
        parse_recommendation({**VALID, "do": []}, ["switchback"])


def test_parse_recommendation_rejects_jargon_in_card_fields():
    for bad in (
        {"why": "It has less bias."},
        {"title": "User_level is best"},
        {"check": "check the false-positive rate"},
        {"do": ["improve coverage"]},
    ):
        with pytest.raises(ValueError, match="jargon"):
            parse_recommendation({**VALID, **bad}, ["switchback"])


def test_parse_recommendation_allows_formal_term_in_parentheses():
    for why in (
        "Splitting people underestimates the lift (bias) by about a quarter.",
        "Splitting people underestimates the lift by about a quarter (bias).",
        "Customers affect each other (spillover), so alternate whole cities.",
    ):
        parsed = parse_recommendation({**VALID, "why": why}, ["switchback"])
        assert parsed["why"] == why


def test_parse_recommendation_still_rejects_jargon_outside_parentheses():
    for bad in (
        {"why": "the bias is 12%"},
        {"why": "the bias (about 12%) is large"},
        {"title": "Switchback keeps bias low (roughly)"},
    ):
        with pytest.raises(ValueError, match="jargon"):
            parse_recommendation({**VALID, **bad}, ["switchback"])


def test_parse_recommendation_strips_do_prefix_and_caps_at_three():
    parsed = parse_recommendation(
        {**VALID, "do": ["Do: first", "second", "third", "fourth"]}, ["switchback"]
    )
    assert parsed["do"] == ["first", "second", "third"]


def test_recommend_uses_model_json_and_logs_step():
    content = json.dumps(VALID)
    log = RoutingLog()
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        nexus=_fake_nexus(content), log=log, preferred_design="user_level",
    )

    assert rec.source == "model"
    assert rec.design == "switchback"
    assert rec.title == VALID["title"]
    assert rec.why == VALID["why"]
    assert rec.do == VALID["do"]
    assert rec.check == VALID["check"]
    assert "Take turns by city" in rec.text
    assert "Check before trusting results:" in rec.text
    assert rec.remaining_risks == ["carryover"]
    assert len(log) == 1
    assert log.records[0].step == "Recommend"
    assert log.records[0].model == "strong-model"


def test_recommend_falls_back_on_jargon_output():
    content = json.dumps({**VALID, "why": "This has a large bias."})
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        nexus=_fake_nexus(content),
    )
    assert rec.source == "fallback"
    assert "jargon" in (rec.fallback_reason or "")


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
    content = json.dumps({**VALID, "recommended_design": "geo"})
    rec = recommend(
        SPEC, ["user_level", "switchback"], ["none", "spillover"], _results(),
        nexus=_fake_nexus(content),
    )

    assert rec.source == "fallback"
    assert rec.design == "switchback"


def test_fallback_recommendation_is_plain_and_structured():
    rec = fallback_recommendation(SPEC, _results(), context={"group_label": "city"})

    assert isinstance(rec, Recommendation)
    assert rec.design == "switchback"
    assert rec.title == "Take turns by city"
    assert "28 days" in rec.why
    assert "stays closest to the real effect" in rec.why
    assert rec.do and all(isinstance(item, str) and item for item in rec.do)
    assert rec.check
    assert rec.remaining_risks == []
    card_text = " ".join([rec.title, rec.why, rec.check, *rec.do]).lower()
    for jargon in ("bias", "fpr", "coverage", "p-value", "user_level", "geo"):
        assert jargon not in card_text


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
    assert any("alternate whole groups" in item for item in rec.do)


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


# ------------------------------------------------- second-opinion reviewer
DESIGNS = ["user_level", "switchback"]
FAILURES = ["none", "spillover"]


def _card(**overrides) -> Recommendation:
    return Recommendation(
        design="switchback",
        title=VALID["title"],
        why=VALID["why"],
        do=list(VALID["do"]),
        check=VALID["check"],
        remaining_risks=["carryover"],
        source="model",
        **overrides,
    )


def test_review_messages_reuse_recommend_payload_plus_the_card():
    messages = build_review_messages(
        _card(), SPEC, DESIGNS, FAILURES, _results(),
        preferred_design="user_level",
        context={"business_type": "e-commerce"},
        sweep_summary=[{"design": "user_level", "breaks_at": 0.1}],
    )

    assert messages[0]["content"] == REVIEW_SYSTEM_PROMPT
    payload = json.loads(messages[1]["content"])
    # Same payload as Recommend, not a second copy of everything.
    assert payload["designs_evaluated"] == DESIGNS
    assert len(payload["results"]) == 4
    assert payload["preferred_design"] == "user_level"
    assert payload["experiment_context"]["business_type"] == "e-commerce"
    assert payload["sweep_summary"][0]["breaks_at"] == 0.1
    card = payload["recommendation_card"]
    assert card["recommended_design"] == "switchback"
    assert card["title"] == VALID["title"]
    assert card["do"] == VALID["do"]
    assert card["remaining_risks"] == ["carryover"]


def test_review_prompt_covers_r0_to_r13_and_plain_language():
    prompt = " ".join(REVIEW_SYSTEM_PROMPT.split())
    for number in range(13):
        assert f"R{number}." in prompt
    assert "R13." in prompt
    assert '"verdict"' in prompt and '"issues"' in prompt and '"revised"' in prompt
    assert "pass" in prompt and "revise" in prompt
    assert 'Do NOT use' not in prompt  # reviewer prompt uses its own wording
    assert 'never use the words "bias"' in prompt.lower()
    assert "recommendation_card" in prompt


def test_review_pass_keeps_the_original_card_and_logs_step():
    content = json.dumps({"verdict": "pass", "issues": [], "revised": None})
    log = RoutingLog()
    original = _card()
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(),
        nexus=_fake_nexus(content), log=log,
    )

    assert isinstance(result, ReviewResult)
    assert result.verdict == "pass"
    assert result.source == "passed"
    assert result.issues == []
    assert result.recommendation == original
    assert len(log) == 1
    assert log.records[0].step == "Review"
    assert log.records[0].model == "strong-model"


def test_review_revise_with_valid_card_adopts_it():
    revised = {
        **VALID,
        "title": "Take turns by city, switching every 5 days",
        "why": "Taking turns keeps **about 95% of the real effect**.",
    }
    content = json.dumps(
        {"verdict": "revise", "issues": ["the why line lacks the key number"], "revised": revised}
    )
    original = _card()
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
    )

    assert result.verdict == "revise"
    assert result.source == "revised"
    assert result.issues == ["the why line lacks the key number"]
    assert result.recommendation is not original
    assert result.recommendation.title == revised["title"]
    assert result.recommendation.why == revised["why"]
    assert result.recommendation.design == "switchback"
    # Missing remaining_risks in the rewrite inherits the original's when the
    # design is unchanged.
    assert result.recommendation.remaining_risks == ["carryover"]


def test_review_revise_with_invalid_cards_keeps_the_original():
    original = _card()
    for bad in (
        {**VALID, "recommended_design": "geo"},  # design not evaluated
        {**VALID, "why": "This has a large bias."},  # jargon outside parens
        {**VALID, "why": ""},  # empty field
        {k: v for k, v in VALID.items() if k != "check"},  # missing field
    ):
        content = json.dumps(
            {"verdict": "revise", "issues": ["quote the key number"], "revised": bad}
        )
        result = review_recommendation(
            original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
        )
        assert result.verdict == "revise"
        assert result.source == "kept"
        assert result.recommendation == original
        assert result.issues == ["quote the key number"]
        assert result.reason  # says why the rewrite was not adopted


def test_review_pass_with_a_revised_card_does_not_adopt_it():
    revised = {**VALID, "title": "A different title entirely"}
    content = json.dumps({"verdict": "pass", "issues": [], "revised": revised})
    original = _card()
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
    )

    assert result.verdict == "pass"
    assert result.source == "passed"
    assert result.recommendation == original


def test_review_revise_without_revised_card_keeps_the_original():
    content = json.dumps({"verdict": "revise", "issues": ["wrong design"], "revised": None})
    original = _card()
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
    )

    assert result.source == "kept"
    assert result.recommendation == original
    assert "no revised card" in (result.reason or "")


def test_review_cannot_change_the_design():
    """The reviewer may change wording only: the design comes from the numbers.

    Seen live in the integration benchmark (S9): the reviewer rewrote the card
    around a different design and it was adopted, flipping the scenario's
    answer. A revision that proposes a different design is not adopted; the
    original card stays and a visible disagreement note is recorded.
    """
    other = {**VALID, "recommended_design": "user_level", "title": "Split people"}
    original = _card()  # switchback
    content = json.dumps(
        {
            "verdict": "revise",
            "issues": ["a plain shopper split would need fewer cities"],
            "revised": other,
        }
    )
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
    )

    assert result.verdict == "revise"
    assert result.source == "kept"
    assert result.recommendation is original  # design AND wording unchanged
    assert result.recommendation.design == "switchback"
    assert result.recommendation.title == original.title
    assert "only wording changes are allowed" in (result.reason or "")
    assert result.disagreement == (
        "Second opinion disagrees: a plain shopper split would need fewer cities"
    )

    # Same rejection when the reviewer gives no issue: the note falls back to
    # naming the design it suggests.
    content = json.dumps({"verdict": "revise", "issues": [], "revised": other})
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
    )
    assert result.source == "kept"
    assert result.recommendation is original
    assert result.disagreement == (
        "Second opinion disagrees: it suggests Split people instead"
    )


def test_review_revision_that_keeps_the_design_is_adopted():
    # Wording-only fixes (same design) are still adopted as before.
    revised = {**VALID, "why": "Taking turns keeps **about 95% of the real effect**."}
    content = json.dumps(
        {"verdict": "revise", "issues": ["quote the key number"], "revised": revised}
    )
    original = _card()
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=_fake_nexus(content),
    )

    assert result.source == "revised"
    assert result.recommendation.design == original.design
    assert result.recommendation.why == revised["why"]
    assert result.disagreement is None


def test_review_error_returns_unavailable_and_keeps_the_original():
    original = _card()

    class _BoomNexus:
        def complete(self, *args, **kwargs):
            raise RuntimeError("nexus down")

    for nexus in (_BoomNexus(), _fake_nexus("not json at all"), _fake_nexus("{}"), None):
        result = review_recommendation(
            original, SPEC, DESIGNS, FAILURES, _results(), nexus=nexus,
        )
        assert result.verdict == "unavailable"
        assert result.source == "unavailable"
        assert result.recommendation == original
        assert result.reason


def test_parse_review_rejects_unknown_verdict_and_cleans_issues():
    with pytest.raises(ValueError, match="verdict"):
        parse_review({"verdict": "maybe", "issues": []}, DESIGNS)
    with pytest.raises(ValueError, match="object"):
        parse_review(["pass"], DESIGNS)

    parsed = parse_review(
        {
            "verdict": "revise",
            "issues": [
                "the bias is too high",  # jargon outside parentheses -> dropped
                "the why line uses (bias) without a number",  # in parentheses -> kept
                "  short   and   plain  ",
                "third issue",
                "fourth issue",
            ],
            "revised": None,
        },
        DESIGNS,
    )
    assert parsed["issues"] == [
        "the why line uses (bias) without a number",
        "short and plain",
        "third issue",
    ]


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
    for key in ('"title"', '"why"', '"do"', '"check"'):
        assert key in prompt


def test_recommend_prompt_forbids_choosing_a_design_on_the_srm_row():
    prompt = " ".join(
        build_messages(SPEC, ["user_level"], ["peeking"], _results())[0]["content"].split()
    )
    assert "The srm row never decides the design" in prompt
    assert "CUPED is a power booster only" in prompt
    assert "Never recommend CUPED because its srm row looks less bad" in prompt


# ------------------------------------------------- CUPED is not an SRM fix (S11)
def _s11_results() -> pd.DataFrame:
    """The S11 grid from the 2026-12-18 run (200 runs, seed 42).

    Under srm (20% of treated users on old app versions never get the change)
    user_level shows 163% bias and cuped 85% — the pre-period covariate partly
    corrects for who dropped out, without fixing anything. cuped's no-failure
    power is 98% vs 89% for a plain split.
    """
    cells = {
        "user_level": {
            "none": (2.59, 0.03, 0.89, 0.95),
            "srm": (163.04, 1.0, 1.0, 0.0),
            "peeking": (1.9, 0.145, 0.94, 0.985),
            "carryover": (-3.59, 0.035, 0.87, 0.96),
        },
        "cuped": {
            "none": (-2.12, 0.045, 0.98, 0.965),
            "srm": (84.91, 0.82, 1.0, 0.145),
            "peeking": (-2.08, 0.16, 0.965, 0.945),
            "carryover": (1.21, 0.055, 0.96, 0.92),
        },
    }
    rows = []
    for design, by_failure in cells.items():
        for failure, (bias, fpr, power, coverage) in by_failure.items():
            rows.append(
                {
                    "design": design,
                    "failure": failure,
                    "bias_pct": bias,
                    "false_positive_rate": fpr,
                    "power": power,
                    "ci_coverage": coverage,
                }
            )
    return pd.DataFrame(rows)


S11_DESIGNS = ["user_level", "cuped"]
S11_FAILURES = ["none", "srm", "peeking", "carryover"]

CUPED_CARD = {
    "recommended_design": "cuped",
    "title": "Split customers 50/50, adjust with past order history",
    "why": "Adjusting for each customer's past orders spots the 3% lift "
    "**98 times out of 100** versus 89 for a plain split.",
    "do": [
        "randomize only customers on the latest app version",
        "check the customer split is near 50/50",
    ],
    "check": "customers on old app versions cannot load the new checkout",
    "remaining_risks": ["srm"],
}


def test_cuped_power_eligible_needs_pre_period_data_and_a_power_win():
    results = _s11_results()
    # S11's cuped does catch the effect more often (0.98 vs 0.89), but the
    # user never said they have pre-period data on the same users.
    assert cuped_power_eligible(results, pre_period_data=True) is True
    assert cuped_power_eligible(results, pre_period_data=False) is False
    assert cuped_power_eligible(results, pre_period_data=None) is False
    # Equal power is not a power ground.
    tied = results.copy()
    tied.loc[
        (tied["design"] == "cuped") & (tied["failure"] == "none"), "power"
    ] = 0.89
    assert cuped_power_eligible(tied, pre_period_data=True) is False


def test_s11_model_cuped_choice_is_rejected_without_pre_period_data():
    """S11: the model picked cuped off the back of its smaller srm damage."""
    rec = recommend(
        SPEC,
        S11_DESIGNS,
        S11_FAILURES,
        _s11_results(),
        nexus=_fake_nexus(json.dumps(CUPED_CARD)),
        preferred_design="user_level",
        context={"pre_period_data": None},
    )
    assert rec.source == "fallback"
    assert rec.design == "user_level"
    assert "cuped" in (rec.fallback_reason or "")
    assert "power grounds" in (rec.fallback_reason or "")


def test_s11_cuped_is_allowed_on_power_grounds_with_pre_period_data():
    rec = recommend(
        SPEC,
        S11_DESIGNS,
        S11_FAILURES,
        _s11_results(),
        nexus=_fake_nexus(json.dumps(CUPED_CARD)),
        preferred_design="user_level",
        context={
            "pre_period_data": True,
            "user_text": "only customers on the latest app version can get the new checkout",
        },
    )
    assert rec.source == "model"
    assert rec.design == "cuped"


def test_s11_fallback_never_picks_cuped_because_of_the_srm_row():
    # Without pre-period data cuped is excluded outright: user_level wins.
    rec = fallback_recommendation(SPEC, _s11_results())
    assert rec.design == "user_level"
    # With pre-period data cuped is eligible on power grounds (98% vs 89%),
    # and the srm row is not part of the ranking.
    rec = fallback_recommendation(
        SPEC, _s11_results(), context={"pre_period_data": True}
    )
    assert rec.design == "cuped"


def test_cuped_is_not_chosen_when_only_the_srm_row_favours_it():
    # cuped is slightly weaker on the no-failure row (0.88 vs 0.90) but its
    # srm row is half as bad (80 vs 160). Even with pre-period data, that is
    # not a power ground: neither the model's choice nor the fallback may
    # pick cuped here.
    results = _s11_results()
    results.loc[
        (results["design"] == "cuped") & (results["failure"] == "none"), "power"
    ] = 0.88
    results.loc[
        (results["design"] == "user_level") & (results["failure"] == "none"), "power"
    ] = 0.90
    results.loc[
        (results["design"] == "cuped") & (results["failure"] == "srm"), "bias_pct"
    ] = 80.0
    results.loc[
        (results["design"] == "user_level") & (results["failure"] == "srm"), "bias_pct"
    ] = 160.0
    context = {
        "pre_period_data": True,
        "user_text": "only customers on the latest app version can get the new checkout",
    }

    rec = recommend(
        SPEC,
        S11_DESIGNS,
        S11_FAILURES,
        results,
        nexus=_fake_nexus(json.dumps(CUPED_CARD)),
        context=context,
    )
    assert rec.source == "fallback"
    assert rec.design == "user_level"
    assert fallback_recommendation(SPEC, results, context=context).design == "user_level"


def _cutoff_then_valid_nexus(content: str) -> tuple[NexusClient, list[int]]:
    """First reply is cut off at the token cap (no JSON), the retry succeeds."""
    budgets: list[int] = []

    def _create(**kwargs):
        budgets.append(kwargs["max_tokens"])
        response = _FakeResponse("" if len(budgets) == 1 else content)
        if len(budgets) == 1:
            response.choices[0].finish_reason = "length"
        else:
            response.choices[0].finish_reason = "stop"
        return response

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
    )
    return NexusClient("fw-test", client=client), budgets


def test_recommend_retries_once_when_cut_off_by_token_cap():
    nexus, budgets = _cutoff_then_valid_nexus(json.dumps(VALID))
    result = recommend(SPEC, DESIGNS, FAILURES, _results(), nexus=nexus)
    assert result.source == "model" and result.design == "switchback"
    assert budgets == [8192, 16384]


def test_review_retries_once_when_cut_off_by_token_cap():
    """Seen live on S1: Review cut off at 4,096 completion tokens, no JSON."""
    payload = json.dumps({"verdict": "pass", "issues": [], "revised": None})
    nexus, budgets = _cutoff_then_valid_nexus(payload)
    original = Recommendation(design="switchback", title="t", why="w", do=["d"], check="c")
    log = RoutingLog()
    result = review_recommendation(
        original, SPEC, DESIGNS, FAILURES, _results(), nexus=nexus, log=log
    )
    assert result.verdict == "pass" and result.source == "passed"
    assert budgets == [8192, 16384]
    # #11/#29: the retry is its own labelled row, never a second "Review".
    assert [record.step for record in log.records] == ["Review", "Review (retry)"]


# ------------------------------------------------- small-volume logic (#22, #23)
# Synthetic results and crash tables only: the rules are driven by power, the
# intake risk ratings and the crash-test verdicts, never by scenario specifics.

SMALL_SPEC = {**SIMULATION_DEFAULTS, "n_users": 15_000, "n_regions": 20}
HIGH_SPILLOVER = {"spillover": {"level": "high", "why": "people share a pool"}}


def _small_results(powers, *, spillover_bias=None):
    """A synthetic grid: one none row per design, plus a spillover row whose
    bias is set independently (to prove the default intensities never decide)."""
    spillover_bias = spillover_bias or {}
    rows = []
    for design, power in powers.items():
        rows.append(
            {
                "design": design, "failure": "none", "bias_pct": 0.5,
                "false_positive_rate": 0.05, "power": power, "ci_coverage": 0.95,
            }
        )
        rows.append(
            {
                "design": design, "failure": "spillover",
                "bias_pct": spillover_bias.get(design, 2.0),
                "false_positive_rate": 0.05, "power": power, "ci_coverage": 0.94,
            }
        )
    return pd.DataFrame(rows)


def _crash_cell(design, problem, verdict):
    return {
        "design": design, "problem": problem, "verdict": verdict, "breaks_at": None,
        "icon": ICONS[verdict], "headline": "", "detail": "", "fix": "",
    }


def _small_crash(none_verdicts, spillover_verdicts):
    rows = []
    for design, verdict in none_verdicts.items():
        rows.append(_crash_cell(design, "none", verdict))
    for design, verdict in spillover_verdicts.items():
        rows.append(_crash_cell(design, "spillover", verdict))
    return pd.DataFrame(rows, columns=list(SUMMARY_COLUMNS))


def _card_text(rec):
    return " ".join([rec.title, rec.why, rec.check, *rec.do])


def _assert_plain_language(rec):
    for text in [rec.title, rec.why, rec.check, *rec.do]:
        match = _JARGON.search(_outside_parentheses(text))
        assert match is None, f"jargon {match and match.group(0)!r} in {text!r}"


def test_all_underpowered_skips_the_broken_cluster_design():
    """#22 + #23: everything is too small, and the most-powered design (geo)
    breaks at the smallest amount of a HIGH-rated risk — so the most-powered
    SAFE design wins, the card leads with too-small, and the fixes and the
    duration line are all there."""
    results = _small_results({"user_level": 0.31, "geo": 0.44, "switchback": 0.28})
    crash = _small_crash(
        {d: "underpowered" for d in ("user_level", "geo", "switchback")},
        {
            "user_level": "breaks_past",
            "geo": "breaks_at_smallest",  # the HIGH-rated column
            "switchback": "never_breaks",
        },
    )
    guidance = build_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
        context={"pre_period_data": None},
    )
    assert guidance["all_underpowered"] is True
    assert guidance["high_risk_breaks"] == {"geo": ["spillover"]}
    assert guidance["every_design_broken"] is False

    rec = fallback_recommendation(
        SMALL_SPEC, results, context={"pre_period_data": None}, guidance=guidance
    )
    assert rec.design == "user_level"  # geo had the most power but is broken
    assert rec.too_small is True
    text = _card_text(rec)
    assert "too small to detect" in rec.title.lower()
    assert "too small to detect" in rec.why.lower()
    # Concrete fixes: the two analytic numbers (weeks to 80% power and the
    # smallest reliable lift), a bigger-change first Do bullet, and CUPED
    # (no pre-period data stated -> "if you have past data").
    lift = smallest_detectable_effect(SMALL_SPEC)
    assert lift is not None and f"{lift:.0%}" in text
    assert "reliably detect" in text
    assert "over a year" in text
    assert "80%" in text
    assert rec.do[0].lower().startswith("test a bigger change")
    assert "if you have past data" in text
    assert "(power)" in text
    _assert_plain_language(rec)


def test_all_underpowered_with_no_high_risk_break_picks_most_powered():
    """#23: nothing is broken in a HIGH column, so the most-powered design
    wins even though another design looks better on the failure rows — the
    illustrative default intensities never decide the design."""
    # user_level has the clean spillover row; switchback has the most power.
    results = _small_results(
        {"user_level": 0.31, "switchback": 0.44},
        spillover_bias={"user_level": 1.0, "switchback": 40.0},
    )
    crash = _small_crash(
        {"user_level": "underpowered", "switchback": "underpowered"},
        {"user_level": "never_breaks", "switchback": "breaks_past"},
    )
    sharing = {"user_text": "Customers share drivers across the city."}
    guidance = build_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
        context=sharing,
    )
    assert guidance["every_design_broken"] is False
    assert guidance["has_sharing_evidence"] is True
    rec = fallback_recommendation(
        SMALL_SPEC, results, context=sharing, guidance=guidance
    )
    assert rec.design == "switchback"
    assert rec.too_small is True
    assert "too small to detect" in rec.title.lower()

    # Same pick from the results alone when no crash table is available.
    assert fallback_recommendation(
        SMALL_SPEC, results, context=sharing
    ).design == "switchback"


def test_one_powered_design_that_holds_wins_and_no_too_small_branch():
    """The too-small branch does not fire when a design is powered and holds
    on every HIGH-rated column, even if a broken design has cleaner default
    failure rows."""
    results = _small_results(
        {"user_level": 0.92, "geo": 0.40},
        spillover_bias={"user_level": 40.0, "geo": 1.0},
    )
    crash = _small_crash(
        {"user_level": "works", "geo": "underpowered"},
        {"user_level": "never_breaks", "geo": "breaks_at_smallest"},
    )
    guidance = build_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
    )
    assert guidance["all_underpowered"] is False
    rec = fallback_recommendation(SMALL_SPEC, results, guidance=guidance)
    assert rec.design == "user_level"
    assert rec.too_small is False
    text = _card_text(rec).lower()
    assert "too small to detect" not in text
    assert "stays closest to the real effect" in text


def test_every_design_broken_is_said_plainly_and_least_bad_is_most_powered():
    """#22: when every design breaks at the smallest amount of a HIGH-rated
    risk, the card says so explicitly and names the most-powered design as
    the least-bad option."""
    results = _small_results({"user_level": 0.92, "geo": 0.85})
    crash = _small_crash(
        {"user_level": "works", "geo": "works"},
        {"user_level": "breaks_at_smallest", "geo": "breaks_at_smallest"},
    )
    guidance = build_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
    )
    assert guidance["every_design_broken"] is True
    rec = fallback_recommendation(SMALL_SPEC, results, guidance=guidance)
    assert rec.design == "user_level"  # most powered, so least-bad
    assert rec.too_small is False
    text = _card_text(rec)
    assert "No tested design holds up" in rec.title
    assert "least-bad option" in text
    assert "smallest amount" in text
    assert "spillover" in text  # formal term, in parentheses in the card
    _assert_plain_language(rec)


def test_model_card_picking_a_broken_design_is_rejected():
    """#22 on the model path: a card that recommends a design with a HIGH-risk
    break at the smallest amount is rejected and the deterministic fallback
    picks a safe design."""
    results = _small_results({"user_level": 0.92, "geo": 0.85})
    crash = _small_crash(
        {"user_level": "works", "geo": "works"},
        {"user_level": "never_breaks", "geo": "breaks_at_smallest"},
    )
    guidance = build_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
    )
    broken_card = {
        "recommended_design": "geo",
        "title": "Split whole cities",
        "why": "Splitting whole cities keeps the answer close to the real effect.",
        "do": ["fix the end date in advance"],
        "check": "the split of cities is close to 50/50",
        "remaining_risks": [],
    }
    rec = recommend(
        SMALL_SPEC,
        ["user_level", "geo"],
        ["none", "spillover"],
        results,
        nexus=_fake_nexus(json.dumps(broken_card)),
        guidance=guidance,
    )
    assert rec.source == "fallback"
    assert rec.design == "user_level"
    assert "breaks at the smallest amount" in (rec.fallback_reason or "")

    # The same card for the safe design passes through untouched (its Do
    # bullet names the unit the design randomizes).
    safe_card = {
        **broken_card,
        "recommended_design": "user_level",
        "title": "Split people",
        "do": ["split people 50/50 between the two versions", "fix the end date in advance"],
        "check": "the split of people is close to 50/50",
    }
    rec = recommend(
        SMALL_SPEC,
        ["user_level", "geo"],
        ["none", "spillover"],
        results,
        nexus=_fake_nexus(json.dumps(safe_card)),
        guidance=guidance,
    )
    assert rec.source == "model" and rec.design == "user_level"


def test_build_messages_includes_the_guidance():
    results = _small_results({"user_level": 0.31, "geo": 0.44})
    crash = _small_crash(
        {"user_level": "underpowered", "geo": "underpowered"},
        {"user_level": "never_breaks", "geo": "breaks_at_smallest"},
    )
    guidance = build_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
    )
    messages = build_messages(
        SMALL_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        guidance=guidance,
    )
    payload = json.loads(messages[1]["content"])
    assert payload["guidance"]["all_underpowered"] is True
    assert payload["guidance"]["high_risk_breaks"] == {"geo": ["spillover"]}
    assert payload["guidance"]["power_by_design"] == {"user_level": 0.31, "geo": 0.44}
    assert payload["guidance"]["smallest_detectable_lift"]["geo"] > (
        payload["guidance"]["smallest_detectable_lift"]["user_level"]
    )
    assert payload["guidance"]["needed_duration_weeks"]["geo"] == "over a year"
    assert payload["guidance"]["needed_duration_weeks"]["user_level"] == "over a year"
    assert payload["guidance"]["groups"] == 20


def test_recommend_prompt_states_the_small_volume_rules():
    prompt = " ".join(
        build_messages(
            SMALL_SPEC, ["user_level"], ["spillover"], _results()
        )[0]["content"].split()
    )
    assert "Never recommend a design that appears in that map" in prompt
    assert "No tested design holds up" in prompt
    assert "lead the title and why with that in plain words" in prompt
    assert '"smallest_detectable_lift"' in prompt
    assert '"needed_duration_weeks"' in prompt
    assert "over a year" in prompt
    assert "adding more groups is the main lever" in prompt
    # The rules stay general: no scenario, industry or group-count specifics.
    for word in ("restaurant", "SaaS", "company", "1,200", "15,000"):
        assert word not in prompt


# ------------------------------------------- card wording rules (prompt 2)
# One test per deterministic check: a card that breaks the rule is retried
# once with the reason, then falls back; a compliant card goes through.

P2_SPEC = {**SIMULATION_DEFAULTS, "n_users": 50_000, "n_regions": 20, "days": 28}
P2_CONTEXT = {"group_label": "city", "pre_period_data": None}

P2_USER_CARD = {
    "recommended_design": "user_level",
    "title": "Split people 50/50 for the full 28 days",
    "why": "Splitting people keeps the answer close: it catches a 3% lift "
    "**92 times out of 100**.",
    "do": ["split people 50/50 between the two versions", "fix the end date in advance"],
    "check": "the split of customers is close to 50/50 before reading results",
    "remaining_risks": [],
}


def _scripted_nexus(*contents):
    """Fake client that replies with the given contents in order (repeating
    the last one) and records every call's messages."""
    replies = list(contents)
    calls: list[list[dict[str, str]]] = []

    def _create(**kwargs):
        calls.append(kwargs["messages"])
        return _FakeResponse(replies.pop(0) if len(replies) > 1 else replies[0])

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=_create))
    )
    return NexusClient("fw-test", client=client), calls


def _p2_guidance(
    results,
    *,
    risk_ratings=None,
    sweeps=None,
    spec=P2_SPEC,
    context=P2_CONTEXT,
    crash=None,
):
    return build_guidance(
        results,
        crash=crash,
        risk_ratings=risk_ratings,
        spec=spec,
        context=context,
        sweeps=sweeps,
    )


def _peeking_sweeps():
    return pd.DataFrame(
        [
            {
                "design": "user_level", "failure": "peeking", "param": "peek_daily",
                "intensity": 7.0, "false_positive_rate": 0.145,
            },
            {
                "design": "geo", "failure": "peeking", "param": "peek_daily",
                "intensity": 7.0, "false_positive_rate": 0.19,
            },
        ]
    )


def _as_parsed(rec: Recommendation) -> dict[str, object]:
    return {
        "recommended_design": rec.design,
        "title": rec.title,
        "why": rec.why,
        "do": list(rec.do),
        "check": rec.check,
        "remaining_risks": list(rec.remaining_risks),
    }


def test_card_format_retries_a_fourth_do_bullet_then_falls_back():
    """Rule 1: at most 3 Do bullets. A 4-bullet card is retried once with the
    reason (the retry message carries it) and then falls back."""
    results = _small_results({"user_level": 0.92, "geo": 0.85})
    guidance = _p2_guidance(results)
    bad = {
        **P2_USER_CARD,
        "do": [
            "split people 50/50 between the two versions",
            "fix the end date in advance",
            "don't stop early",
            "check the split before reading results",
        ],
    }
    nexus, calls = _scripted_nexus(json.dumps(bad), json.dumps(bad))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2  # one retry with the reason
    assert "more than 3 Do bullets" in calls[1][-1]["content"]
    assert rec.source == "fallback"
    assert "more than 3 Do bullets" in (rec.fallback_reason or "")
    assert 1 <= len(rec.do) <= 3

    # A compliant 3-bullet card goes through in one call.
    nexus, calls = _scripted_nexus(json.dumps(P2_USER_CARD))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model"


def test_too_small_card_requires_length_line_and_bigger_change_first_bullet():
    """5d: when the needed length is more than 3x the current test, the why
    gives the two analytic numbers and the first Do bullet recommends a
    bigger change. A card missing them is retried once; a compliant card is
    adopted."""
    from experiment_flight_sim.analytic import needed_duration_weeks

    results = _small_results({"user_level": 0.31})
    crash = _small_crash(
        {"user_level": "underpowered"}, {"user_level": "breaks_past"}
    )
    guidance = _p2_guidance(results, crash=crash, spec=SMALL_SPEC)
    weeks = needed_duration_weeks(SMALL_SPEC)
    assert weeks is not None and (not math.isfinite(weeks) or weeks > 12)
    lift = smallest_detectable_effect(SMALL_SPEC)
    assert lift is not None
    bad = {
        "recommended_design": "user_level",
        "title": "Too small to detect the lift",
        "why": "Every tested way of running this is too small to detect an "
        "effect of your size: the best would spot it about 31 times out of 100.",
        "do": [
            "split people 50/50 between the two versions",
            "add more people, or more groups, before running the test",
            "if you have past data on the same people, use it to cut noise (CUPED)",
        ],
        "check": "the split of customers is close to 50/50 before reading results",
        "remaining_risks": [],
    }
    fixed = {
        **bad,
        "why": bad["why"]
        + f" The smallest lift it can reliably detect is about {lift:.0%}; to "
        "have an 80% chance of catching a lift this size, the test would need "
        "over a year (power).",
        "do": [
            f"test a bigger change — at least about {lift:.0%}",
            "split people 50/50 between the two versions",
            "if you have past data on the same people, use it to cut noise (CUPED)",
        ],
    }
    nexus, calls = _scripted_nexus(json.dumps(bad), json.dumps(fixed))
    rec = recommend(
        SMALL_SPEC, ["user_level"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2
    retry_note = calls[1][-1]["content"]
    assert "over a year" in retry_note
    assert "first Do bullet" in retry_note
    assert rec.source == "model"
    assert "over a year" in rec.why
    assert rec.do[0].lower().startswith("test a bigger change")


def test_too_small_card_recommends_running_longer_when_within_three_times():
    """5d: when the needed length is at most 3x the current test, the first
    Do bullet is running longer with the number of weeks."""
    from experiment_flight_sim.analytic import needed_duration_weeks

    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": 60_000,
        "n_regions": 20,
        "days": 28,
        "true_effect": 0.02,
    }
    weeks = needed_duration_weeks(spec)
    assert weeks is not None and math.isfinite(weeks)
    assert weeks * 7 <= 3 * spec["days"]
    results = _small_results({"user_level": 0.30})
    crash = _small_crash(
        {"user_level": "underpowered"}, {"user_level": "never_breaks"}
    )
    guidance = _p2_guidance(results, crash=crash, spec=spec)
    rec = fallback_recommendation(
        spec, results, context=P2_CONTEXT, guidance=guidance
    )
    assert rec.too_small is True
    assert rec.do[0].lower().startswith("run the test")
    assert "weeks" in rec.do[0].lower()
    assert f"about {math.ceil(weeks)} weeks" in rec.why
    lift = smallest_detectable_effect(spec)
    assert lift is not None and f"{lift:.0%}" in rec.why
    assert card_rule_violations(
        _as_parsed(rec), designs=["user_level"], spec=spec,
        context=P2_CONTEXT, guidance=guidance, results=results,
    ) == []


def test_do_bullets_must_name_the_randomization_unit():
    """Rule 2 (#10): the Do bullets name the unit. A geo card that never
    names the groups is retried then falls back (and the fallback card names
    them); a card that does is kept. 'eligible' without a recorded rollout
    is also rejected, and allowed when one was recorded."""
    results = _small_results(
        {"user_level": 0.92, "geo": 0.85},
        spillover_bias={"user_level": 30.0, "geo": 1.0},
    )
    guidance = _p2_guidance(results)

    no_unit = {
        "recommended_design": "geo",
        "title": "Split whole cities",
        "why": "Splitting whole cities keeps the answer close to the real "
        "effect even when people interact.",
        "do": ["fix the end date in advance"],
        "check": "the split of cities is close to 50/50",
        "remaining_risks": [],
    }
    nexus, calls = _scripted_nexus(json.dumps(no_unit), json.dumps(no_unit))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2
    assert rec.source == "fallback"
    assert "must name what the design randomizes" in (rec.fallback_reason or "")
    # The fallback geo card names the unit, using the intake's group word.
    assert rec.design == "geo"
    assert "split whole cities 50/50" in rec.do[0]

    with_unit = {**no_unit, "do": [
        "split whole cities 50/50 between the two versions",
        "fix the end date in advance",
    ]}
    nexus, calls = _scripted_nexus(json.dumps(with_unit))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model" and rec.design == "geo"

    # The user's own word for individuals ("subscribers") counts as people.
    subscribers = {**P2_USER_CARD, "do": [
        "split subscribers 50/50 between the two versions",
        "fix the end date in advance",
    ]}
    nexus, calls = _scripted_nexus(json.dumps(subscribers))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model"

    # "eligible" with no user mention of an eligibility limit is a violation.
    eligible = {**P2_USER_CARD, "do": [
        "split people 50/50 between the two versions",
        "randomize only eligible customers",
    ]}
    nexus, calls = _scripted_nexus(json.dumps(eligible), json.dumps(eligible))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2 and rec.source == "fallback"
    assert 'say "eligible" or describe an eligibility filter only when' in (
        rec.fallback_reason or ""
    )

    # Model-written notes (an srm rating's why, the interference note) do NOT
    # count as the user's own words.
    rollout_guidance = _p2_guidance(
        results,
        risk_ratings={
            "srm": {
                "level": "high",
                "why": "the change only reaches users on the new app version",
            }
        },
    )
    assert rollout_guidance["may_say_eligible"] is False

    # Only the user's own messages mentioning eligibility / only some
    # customers qualifying allow the same card.
    user_context = {
        **P2_CONTEXT,
        "user_text": "only customers on the latest app version can get the change",
    }
    user_guidance = _p2_guidance(results, context=user_context)
    assert user_guidance["may_say_eligible"] is True
    nexus, calls = _scripted_nexus(json.dumps(eligible))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=user_context, guidance=user_guidance,
    )
    assert len(calls) == 1 and rec.source == "model"


def test_switchback_card_must_say_the_washout_when_lingering_is_plausible():
    """Rule 3 (#2): with taking turns and carryover rated above none, the
    card must mention the washout; with carryover rated none it need not."""
    results = _small_results(
        {"user_level": 0.80, "switchback": 0.85},
        spillover_bias={"user_level": 30.0, "switchback": 1.0},
    )
    carryover_medium = {"carryover": {"level": "medium", "why": "the offer lingers"}}
    guidance = _p2_guidance(results, risk_ratings=carryover_medium)
    assert guidance["carryover_rating"] == "medium"

    switchback_card = {
        "recommended_design": "switchback",
        "title": "Take turns by city, switching every 7 days",
        "why": "Taking turns by city keeps the answer close to the real effect.",
        "do": [
            "alternate whole cities, switching every 7 days",
            "fix the end date in advance",
        ],
        "check": "the split of city-days is close to 50/50",
        "remaining_risks": ["carryover"],
    }
    nexus, calls = _scripted_nexus(
        json.dumps(switchback_card), json.dumps(switchback_card)
    )
    rec = recommend(
        P2_SPEC, ["user_level", "switchback"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2
    assert rec.source == "fallback"
    assert "washout" in (rec.fallback_reason or "")
    # The fallback card says the washout.
    assert rec.design == "switchback"
    assert any("washout" in item for item in rec.do)

    with_washout = {
        **switchback_card,
        "do": [
            "alternate whole cities, switching every 7 days",
            "ignore the first day after each switch (washout)",
        ],
    }
    nexus, calls = _scripted_nexus(json.dumps(with_washout))
    rec = recommend(
        P2_SPEC, ["user_level", "switchback"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model"

    # Carryover rated none: the washout is not required.
    none_guidance = _p2_guidance(
        results, risk_ratings={"carryover": {"level": "none", "why": "stops dead"}}
    )
    nexus, calls = _scripted_nexus(json.dumps(switchback_card))
    rec = recommend(
        P2_SPEC, ["user_level", "switchback"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=none_guidance,
    )
    assert len(calls) == 1 and rec.source == "model"


def test_card_numbers_must_match_the_recorded_data():
    """Rule 4 (#3/#13): the look count, the daily wording, the fake-win odds
    and the once-only catch rate all come from the data."""
    results = _small_results({"user_level": 0.92, "geo": 0.85})
    guidance = _p2_guidance(results, sweeps=_peeking_sweeps())
    assert guidance["peeking"]["looks"] == 7
    assert guidance["peeking"]["fake_win_1_in"] == {"user_level": 7, "geo": 5}

    bad_cards = {
        "wrong look count": {
            **P2_USER_CARD,
            "do": [
                "split people 50/50 between the two versions",
                "check the results 28 times during the test",
            ],
        },
        "daily when not recorded": {
            **P2_USER_CARD,
            "do": [
                "split people 50/50 between the two versions",
                "check the dashboard daily for early wins",
            ],
        },
        "wrong fake-win odds": {
            **P2_USER_CARD,
            "why": "Splitting people keeps the answer close: you'd see a fake "
            "win 1 in 5.",
        },
        "catch rate stated twice": {
            **P2_USER_CARD,
            "check": "it spots the lift 92 times out of 100 — both groups same size",
        },
    }
    expected_reason = {
        "wrong look count": "checking sentence must use the recorded number",
        "daily when not recorded": "do not say daily or every day",
        "wrong fake-win odds": "the fake-win odds are 1 in 7",
        "catch rate stated twice": "once on the card, not twice",
    }
    for name, card in bad_cards.items():
        nexus, calls = _scripted_nexus(json.dumps(card), json.dumps(card))
        rec = recommend(
            P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
            nexus=nexus, context=P2_CONTEXT, guidance=guidance,
        )
        assert len(calls) == 2, name
        assert rec.source == "fallback", name
        assert expected_reason[name] in (rec.fallback_reason or ""), name

    # A compliant card quotes the recorded numbers and states power once.
    good = {
        **P2_USER_CARD,
        "do": [
            "split people 50/50 between the two versions",
            "fix the end date in advance — checking 7 times means a fake win "
            "about 1 in 7",
        ],
    }
    nexus, calls = _scripted_nexus(json.dumps(good))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model"

    # Advice against daily checking is not a claim of daily checking.
    warned = {
        **P2_USER_CARD,
        "do": [
            "split people 50/50 between the two versions",
            "don't check daily — check the results 7 times and fix the end date",
        ],
    }
    nexus, calls = _scripted_nexus(json.dumps(warned))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model"


def test_catch_rate_phrasings_are_not_read_as_look_counts():
    """Rule 4, wording: '65 times in 100' and '9 times out of 10' are catch
    rates, not check counts — they must not trip the look-count rule."""
    results = _small_results({"user_level": 0.92, "geo": 0.85})
    guidance = _p2_guidance(results, sweeps=_peeking_sweeps())
    for why in (
        "Splitting people spots the lift 65 times in 100.",
        "Splitting people spots a 3% lift 9 times out of 10.",
    ):
        card = {**P2_USER_CARD, "why": why}
        nexus, calls = _scripted_nexus(json.dumps(card))
        rec = recommend(
            P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
            nexus=nexus, context=P2_CONTEXT, guidance=guidance,
        )
        assert len(calls) == 1, why
        assert rec.source == "model", why


def test_no_assumed_default_intensities_as_facts():
    """Rule 5 (#17/#31): 'assumes 30%' is out; the break-even phrasing is in."""
    results = _small_results({"user_level": 0.92, "geo": 0.85})
    guidance = _p2_guidance(results)
    bad = {
        **P2_USER_CARD,
        "why": "Splitting people assumes 30% of the lift leaks to control "
        "customers, so the answer stays close.",
    }
    nexus, calls = _scripted_nexus(json.dumps(bad), json.dumps(bad))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2
    assert rec.source == "fallback"
    assert "assumed default intensity" in (rec.fallback_reason or "")

    good = {
        **P2_USER_CARD,
        "why": "Splitting people catches a 3% lift **92 times out of 100**; "
        "splitting whole cities instead would be misleading if more than 10% "
        "of the effect leaks (spillover).",
    }
    nexus, calls = _scripted_nexus(json.dumps(good))
    rec = recommend(
        P2_SPEC, ["user_level", "geo"], ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 1 and rec.source == "model"


def test_fallback_cards_pass_every_card_rule():
    """The rule-based card must pass every deterministic check it enforces."""
    sweeps = _peeking_sweeps()
    carryover_medium = {"carryover": {"level": "medium", "why": "lingers"}}

    # (a) Too-small card (user_level).
    results = _small_results({"user_level": 0.31, "geo": 0.44})
    crash = _small_crash(
        {"user_level": "underpowered", "geo": "underpowered"},
        {"user_level": "breaks_past", "geo": "breaks_at_smallest"},
    )
    guidance = _p2_guidance(
        results, crash=crash, risk_ratings=HIGH_SPILLOVER, spec=SMALL_SPEC,
        sweeps=sweeps,
    )
    rec = fallback_recommendation(
        SMALL_SPEC, results, context=P2_CONTEXT, guidance=guidance
    )
    assert card_rule_violations(
        _as_parsed(rec), designs=["user_level", "geo"], spec=SMALL_SPEC,
        context=P2_CONTEXT, guidance=guidance, results=results,
    ) == []

    # (b) Too-small cluster design: no duration number, groups sentence.
    crash_b = _small_crash(
        {"geo": "underpowered"}, {"geo": "never_breaks"}
    )
    results_b = _small_results({"geo": 0.44})
    guidance_b = _p2_guidance(
        results_b, crash=crash_b, spec=SMALL_SPEC, sweeps=sweeps
    )
    rec_b = fallback_recommendation(
        SMALL_SPEC, results_b, context=P2_CONTEXT, guidance=guidance_b
    )
    assert rec_b.design == "geo"
    assert card_rule_violations(
        _as_parsed(rec_b), designs=["geo"], spec=SMALL_SPEC,
        context=P2_CONTEXT, guidance=guidance_b, results=results_b,
    ) == []

    # (c) Normal switchback card with carryover medium and a peeking risk:
    # washout bullet, real peeking numbers.
    results_c = pd.concat(
        [
            _small_results(
                {"user_level": 0.80, "switchback": 0.85},
                spillover_bias={"user_level": 30.0, "switchback": 1.0},
            ),
            pd.DataFrame(
                [
                    {
                        "design": "switchback", "failure": "peeking",
                        "bias_pct": 0.0, "false_positive_rate": 0.145,
                        "power": 0.85, "ci_coverage": 0.95,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    guidance_c = _p2_guidance(
        results_c, risk_ratings=carryover_medium, sweeps=sweeps
    )
    rec_c = fallback_recommendation(
        P2_SPEC, results_c, context=P2_CONTEXT, guidance=guidance_c
    )
    assert rec_c.design == "switchback"
    assert any("washout" in item for item in rec_c.do)
    assert any("fake win about 1 in 7" in item for item in rec_c.do)
    assert card_rule_violations(
        _as_parsed(rec_c), designs=["user_level", "switchback"], spec=P2_SPEC,
        context=P2_CONTEXT, guidance=guidance_c, results=results_c,
    ) == []

    # (d) Every design broken (not underpowered).
    results_d = _small_results({"user_level": 0.92, "geo": 0.85})
    crash_d = _small_crash(
        {"user_level": "works", "geo": "works"},
        {"user_level": "breaks_at_smallest", "geo": "breaks_at_smallest"},
    )
    guidance_d = _p2_guidance(results_d, crash=crash_d, risk_ratings=HIGH_SPILLOVER)
    rec_d = fallback_recommendation(
        P2_SPEC, results_d, context=P2_CONTEXT, guidance=guidance_d
    )
    assert card_rule_violations(
        _as_parsed(rec_d), designs=["user_level", "geo"], spec=P2_SPEC,
        context=P2_CONTEXT, guidance=guidance_d, results=results_d,
    ) == []


def test_recommend_prompt_states_the_card_rules():
    prompt = " ".join(
        build_messages(P2_SPEC, ["user_level"], ["spillover"], _results())[
            0
        ]["content"].split()
    )
    assert 'At most 3 "do" bullets' in prompt
    assert "the FIRST \"do\" bullet" in prompt
    assert "must name what the recommended design randomizes" in prompt
    assert 'Say "eligible" or describe any eligibility filter only when' in prompt
    assert 'The "check" line must name the chosen design' in prompt
    assert "ignore the first day after each switch (washout)" in prompt
    assert "never says \"daily\" unless daily checking was" in prompt
    assert "how often the test catches the effect once" in prompt
    assert "Never state an assumed default intensity as a fact" in prompt


# ------------------------------------ check-line unit and eligibility (#10)
_CHECK_CARDS = {
    "user_level": {
        "do": ["split people 50/50 between the two versions"],
        "good": [
            "the split of customers is close to 50/50 before reading results",
            "both groups of users are the same size before reading results",
        ],
        "bad": [
            "both groups are the same size before reading results",
            "the split of cities is close to 50/50 before reading results",
            "the split of city-days is close to 50/50 before reading results",
        ],
    },
    "geo": {
        "do": ["split whole cities 50/50 between the two versions"],
        "good": [
            "the split of cities is close to 50/50 before reading results",
            "whole cities are balanced 50/50 before reading results",
        ],
        "bad": [
            "the split of users is close to 50/50 before reading results",
            "the split of city-days is close to 50/50 before reading results",
            "the split of people is close to 50/50 before reading results",
        ],
    },
    "switchback": {
        "do": ["alternate whole cities, switching every 7 days"],
        "good": [
            "the split of city-days is close to 50/50 before reading results",
            "the split of cities in each block is close to 50/50",
        ],
        "bad": [
            "the split of cities is close to 50/50 before reading results",
            "the split of user-days is close to 50/50 before reading results",
            "both groups are the same size before reading results",
        ],
    },
}


_CHECK_CARDS["cuped"] = _CHECK_CARDS["user_level"]


def _check_card(design, check):
    spec = _CHECK_CARDS[design]
    return {
        "recommended_design": design,
        "title": "A short title",
        "why": "A plain why sentence.",
        "do": list(spec["do"]),
        "check": check,
        "remaining_risks": [],
    }


@pytest.mark.parametrize("design", sorted(_CHECK_CARDS))
def test_check_line_must_name_the_chosen_designs_unit_only(design):
    context = {"group_label": "city"}
    for check in _CHECK_CARDS[design]["good"]:
        assert card_rule_violations(
            _check_card(design, check),
            designs=[design], spec=P2_SPEC, context=context, guidance={},
        ) == [], check
    for check in _CHECK_CARDS[design]["bad"]:
        violations = card_rule_violations(
            _check_card(design, check),
            designs=[design], spec=P2_SPEC, context=context, guidance={},
        )
        assert any("Check line" in item for item in violations), check


def test_fallback_check_lines_name_each_designs_own_unit():
    cases = [
        ("user_level", {"user_level": 0.92}, "people"),
        ("geo", {"geo": 0.85}, "cities"),
        ("switchback", {"switchback": 0.85}, "city-days"),
    ]
    for design, powers, word in cases:
        results = _small_results(powers)
        rec = fallback_recommendation(P2_SPEC, results, context=P2_CONTEXT)
        assert rec.design == design
        assert word in rec.check
        assert card_rule_violations(
            _as_parsed(rec), designs=[design], spec=P2_SPEC,
            context=P2_CONTEXT, guidance={},
        ) == [], rec.check


@pytest.mark.parametrize(
    "user_text",
    [
        "only some customers can get the new checkout",
        "customers on the latest app version are eligible",
        "we are rolling out to a subset of users",
        "not everyone qualifies for the change",
    ],
)
def test_eligibility_words_are_allowed_when_the_user_said_so(user_text):
    context = {**P2_CONTEXT, "user_text": user_text}
    guidance = _p2_guidance(_small_results({"user_level": 0.92}), context=context)
    assert guidance["may_say_eligible"] is True
    card = {
        **P2_USER_CARD,
        "do": [
            "split people 50/50 between the two versions",
            "randomize only eligible customers",
        ],
    }
    assert card_rule_violations(
        card, designs=["user_level"], spec=P2_SPEC, context=context,
        guidance=guidance,
    ) == []


@pytest.mark.parametrize(
    "model_note_context",
    [
        {"interference_note": "some users are eligible for the rollout"},
        {"user_messages": []},
        {"user_text": "we will test a new checkout button"},
    ],
)
def test_model_notes_or_unrelated_words_do_not_allow_eligible(model_note_context):
    context = {**P2_CONTEXT, **model_note_context}
    guidance = _p2_guidance(
        _small_results({"user_level": 0.92}),
        context=context,
        risk_ratings={
            "srm": {"level": "high", "why": "only reaches eligible app versions"}
        },
    )
    assert guidance["may_say_eligible"] is False
    card = {
        **P2_USER_CARD,
        "do": [
            "split people 50/50 between the two versions",
            "randomize only eligible customers",
        ],
    }
    violations = card_rule_violations(
        card, designs=["user_level"], spec=P2_SPEC, context=context,
        guidance=guidance,
    )
    assert any("eligibility filter" in item for item in violations)


# ----------------------------- underpowered pick by no-failure power (#23)
UNDER_SPEC = {**SIMULATION_DEFAULTS, "n_users": 2_000, "n_regions": 5}


def _underpowered_card(design, check, spec=UNDER_SPEC):
    lift = smallest_detectable_effect(spec, design=design)
    card = _check_card(design, check)
    if lift is not None:
        card["why"] = (
            "A plain why sentence. "
            f"The smallest lift it can reliably detect is about {lift:.0%}; "
            "to have an 80% chance of catching a lift this size, the test "
            "would need over a year (power)."
        )
        card["do"] = [f"test a bigger change — at least about {lift:.0%}"] + card["do"]
    else:
        card["why"] = (
            "A plain why sentence. With this many groups, running longer "
            "barely helps — adding more groups is the main lever."
        )
        card["do"] = ["test a bigger change"] + card["do"]
    return card


SHARING_CONTEXT = {
    **P2_CONTEXT,
    "user_text": "Customers share drivers across the city.",
}


def _underpowered_guidance(
    powers, *, spillover_verdicts=None, risk_ratings=None, context=SHARING_CONTEXT
):
    results = _small_results(powers)
    crash = _small_crash(
        {design: "underpowered" for design in powers},
        spillover_verdicts or {design: "never_breaks" for design in powers},
    )
    guidance = build_guidance(
        results,
        crash=crash,
        risk_ratings=risk_ratings,
        spec=UNDER_SPEC,
        context=context,
    )
    return results, guidance


def test_underpowered_card_must_pick_the_highest_no_failure_power_allowed_design():
    powers = {"user_level": 0.10, "switchback": 0.18, "geo": 0.04}
    results, guidance = _underpowered_guidance(powers)
    assert guidance["all_underpowered"] is True
    assert guidance["high_risk_breaks"] == {}
    assert guidance["power_by_design"] == powers

    high = _underpowered_card("switchback", "the split of city-days is close to 50/50")
    assert card_rule_violations(
        high, designs=list(powers), spec=UNDER_SPEC, context=P2_CONTEXT,
        guidance=guidance, results=results,
    ) == []

    for lower, check in [
        ("user_level", "the split of customers is close to 50/50"),
        ("geo", "the split of cities is close to 50/50"),
    ]:
        card = _underpowered_card(lower, check)
        violations = card_rule_violations(
            card, designs=list(powers), spec=UNDER_SPEC, context=P2_CONTEXT,
            guidance=guidance, results=results,
        )
        assert any("higher power with no failure" in item for item in violations), lower

    # The model card naming the lower-power design is retried once, then the
    # deterministic fallback picks choose_design's highest-power design.
    low_card = _underpowered_card("user_level", "the split of customers is close to 50/50")
    nexus, calls = _scripted_nexus(json.dumps(low_card), json.dumps(low_card))
    rec = recommend(
        UNDER_SPEC, list(powers), ["none", "spillover"], results,
        nexus=nexus, context=P2_CONTEXT, guidance=guidance,
    )
    assert len(calls) == 2
    assert rec.source == "fallback"
    assert rec.design == "switchback"


def test_underpowered_pick_excludes_only_high_rated_red_breaks():
    powers = {"user_level": 0.10, "switchback": 0.18, "geo": 0.04}
    high_spillover = {"spillover": {"level": "high", "why": "drivers are shared"}}

    # ⚠️ "breaks past X%" in a HIGH column does not exclude switchback.
    results, guidance = _underpowered_guidance(
        powers,
        spillover_verdicts={
            "user_level": "breaks_past",
            "switchback": "breaks_past",
            "geo": "never_breaks",
        },
        risk_ratings=high_spillover,
    )
    assert guidance["high_risk_breaks"] == {}
    card = _underpowered_card("switchback", "the split of city-days is close to 50/50")
    assert card_rule_violations(
        card, designs=list(powers), spec=UNDER_SPEC, context=P2_CONTEXT,
        guidance=guidance, results=results,
    ) == []

    # ❌ "breaks at the smallest amount" in a HIGH column excludes switchback;
    # user_level is then the highest-power allowed design.
    results, guidance = _underpowered_guidance(
        powers,
        spillover_verdicts={
            "user_level": "never_breaks",
            "switchback": "breaks_at_smallest",
            "geo": "never_breaks",
        },
        risk_ratings=high_spillover,
    )
    assert guidance["high_risk_breaks"] == {"switchback": ["spillover"]}
    user_card = _underpowered_card("user_level", "the split of customers is close to 50/50")
    assert card_rule_violations(
        user_card, designs=list(powers), spec=UNDER_SPEC, context=P2_CONTEXT,
        guidance=guidance, results=results,
    ) == []
    geo_card = _underpowered_card("geo", "the split of cities is close to 50/50")
    assert any(
        "higher power with no failure" in item
        for item in card_rule_violations(
            geo_card, designs=list(powers), spec=UNDER_SPEC, context=P2_CONTEXT,
            guidance=guidance, results=results,
        )
    )


# ------------------------------- check-line conditions from user words only
@pytest.mark.parametrize(
    "check, condition_word",
    [
        ("customers on old app versions can't get the change", "app version"),
        ("the split of customers on new phones is close to 50/50", "phone"),
        ("customers whose email passes spam filters are balanced", "spam"),
        ("the split of eligible customers is close to 50/50", "eligible"),
    ],
)
def test_check_line_cannot_name_conditions_absent_from_user_words(
    check, condition_word
):
    context = {"group_label": "city", "user_text": "we will test a new checkout button"}
    guidance = _p2_guidance(_small_results({"user_level": 0.92}), context=context)
    card = _check_card("user_level", check)
    violations = card_rule_violations(
        card, designs=["user_level"], spec=P2_SPEC, context=context,
        guidance=guidance,
    )
    assert any("user's own messages do not mention" in item for item in violations)

    allowed_context = {
        **context,
        "user_text": f"we will test it on {condition_word}",
    }
    allowed_guidance = _p2_guidance(
        _small_results({"user_level": 0.92}), context=allowed_context
    )
    assert card_rule_violations(
        card, designs=["user_level"], spec=P2_SPEC, context=allowed_context,
        guidance=allowed_guidance,
    ) == []


def test_check_line_conditions_ignore_model_written_notes():
    context = {
        "group_label": "city",
        "interference_note": "old app versions can't load the change",
        "user_text": "we will test a new checkout button",
    }
    guidance = _p2_guidance(
        _small_results({"user_level": 0.92}),
        context=context,
        risk_ratings={"srm": {"level": "high", "why": "old app versions miss it"}},
    )
    card = _check_card("user_level", "customers on old app versions can't get the change")
    violations = card_rule_violations(
        card, designs=["user_level"], spec=P2_SPEC, context=context,
        guidance=guidance,
    )
    assert any("user's own messages do not mention" in item for item in violations)


# ------------------------------- length line whenever power < 0.8 (5d)
@pytest.mark.parametrize(
    "n_users, days, effect",
    [
        (60_000, 28, 0.02),   # needed length within 3x the current test
        (2_000, 28, 0.03),    # never reaches 80% power: over a year
    ],
)
def test_too_small_card_length_line_and_first_bullet_follow_analytic(
    n_users, days, effect
):
    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": n_users,
        "n_regions": 5,
        "days": days,
        "true_effect": effect,
    }
    weeks = needed_duration_weeks(spec)
    lift = smallest_detectable_effect(spec)
    assert weeks is not None and lift is not None
    results = _small_results({"user_level": 0.30})
    crash = _small_crash(
        {"user_level": "underpowered"}, {"user_level": "never_breaks"}
    )
    guidance = build_guidance(
        results, crash=crash, spec=spec, context=P2_CONTEXT
    )
    rec = fallback_recommendation(
        spec, results, context=P2_CONTEXT, guidance=guidance
    )
    assert rec.too_small is True
    if not math.isfinite(weeks) or weeks > 52:
        assert "over a year" in rec.why
    else:
        assert f"about {math.ceil(weeks)} weeks" in rec.why
    assert f"{lift:.0%}" in rec.why
    assert "80%" in rec.why
    within_three = math.isfinite(weeks) and weeks * 7 <= 3 * days
    if within_three:
        assert rec.do[0].lower().startswith("run the test")
        assert "weeks" in rec.do[0].lower()
    else:
        assert rec.do[0].lower().startswith("test a bigger change")
    assert card_rule_violations(
        _as_parsed(rec), designs=["user_level"], spec=spec,
        context=P2_CONTEXT, guidance=guidance, results=results,
    ) == []


def test_length_line_shown_when_power_is_below_80_but_not_too_small():
    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": 50_000,
        "n_regions": 20,
        "days": 28,
        "true_effect": 0.02,
    }
    assert 0.5 <= user_level_power(spec) < 0.8
    results = _small_results({"user_level": 0.70})
    guidance = build_guidance(results, spec=spec, context=P2_CONTEXT)
    rec = fallback_recommendation(
        spec, results, context=P2_CONTEXT, guidance=guidance
    )
    assert rec.too_small is False
    assert "too small to detect" not in rec.title.lower()
    weeks = needed_duration_weeks(spec)
    lift = smallest_detectable_effect(spec)
    assert weeks is not None and lift is not None
    assert f"about {math.ceil(weeks)} weeks" in rec.why
    assert f"{lift:.0%}" in rec.why
    assert "80%" in rec.why
    assert card_rule_violations(
        _as_parsed(rec), designs=["user_level"], spec=spec,
        context=P2_CONTEXT, guidance=guidance, results=results,
    ) == []


def test_low_power_card_without_length_line_is_retried_once():
    spec = {
        **SIMULATION_DEFAULTS,
        "n_users": 50_000,
        "n_regions": 20,
        "days": 28,
        "true_effect": 0.02,
    }
    results = _small_results({"user_level": 0.70})
    guidance = build_guidance(results, spec=spec, context=P2_CONTEXT)
    card = {
        "recommended_design": "user_level",
        "title": "Split people for the full 28 days",
        "why": "Splitting people catches a 2% lift **70 times out of 100**.",
        "do": [
            "split people 50/50 between the two versions",
            "fix the end date in advance",
        ],
        "check": "the split of customers is close to 50/50",
        "remaining_risks": [],
    }
    violations = card_rule_violations(
        card, designs=["user_level"], spec=spec, context=P2_CONTEXT,
        guidance=guidance, results=results,
    )
    assert any("below 80% power" in item for item in violations)
    weeks = needed_duration_weeks(spec)
    lift = smallest_detectable_effect(spec)
    fixed = {
        **card,
        "why": card["why"]
        + f" The smallest lift it can reliably detect is about {lift:.0%}; "
        "to have an 80% chance of catching a lift this size, the test would "
        f"need about {math.ceil(weeks)} weeks (power).",
    }
    assert card_rule_violations(
        fixed, designs=["user_level"], spec=spec, context=P2_CONTEXT,
        guidance=guidance, results=results,
    ) == []


# --------- underpowered without sharing evidence keeps the simplest design
NO_SHARING_CONTEXT = {
    **P2_CONTEXT,
    "user_text": "Nothing is shared — customers don't affect each other.",
}


def test_underpowered_without_sharing_evidence_picks_simplest_design():
    powers = {"user_level": 0.10, "switchback": 0.18, "geo": 0.04}
    results, guidance = _underpowered_guidance(powers, context=NO_SHARING_CONTEXT)
    assert guidance["all_underpowered"] is True
    assert guidance["has_sharing_evidence"] is False
    choice = choose_design(results, pre_period_data=None, guidance=guidance)
    assert choice.design == "user_level"
    rec = fallback_recommendation(
        UNDER_SPEC, results, context=NO_SHARING_CONTEXT, guidance=guidance
    )
    assert rec.design == "user_level"
    assert rec.too_small is True
    # Why-not line gives the higher-power design's number.
    assert "18%" in rec.why
    assert "no shared resource" in rec.why
    assert card_rule_violations(
        _as_parsed(rec), designs=list(powers), spec=UNDER_SPEC,
        context=NO_SHARING_CONTEXT, guidance=guidance, results=results,
    ) == []

    base = _underpowered_card("user_level", "the split of customers is close to 50/50")
    violations = card_rule_violations(
        base, designs=list(powers), spec=UNDER_SPEC,
        context=NO_SHARING_CONTEXT, guidance=guidance, results=results,
    )
    assert any("why must say why not switchback" in item for item in violations)
    assert any("18%" in item for item in violations)
    good = {
        **base,
        "why": base["why"]
        + " Take turns by city would have about a 18% chance to spot it "
        "(power), but with no shared resource the simpler Split people is "
        "the right test.",
    }
    assert card_rule_violations(
        good, designs=list(powers), spec=UNDER_SPEC,
        context=NO_SHARING_CONTEXT, guidance=guidance, results=results,
    ) == []
    wrong = _underpowered_card("switchback", "the split of city-days is close to 50/50")
    violations = card_rule_violations(
        wrong, designs=list(powers), spec=UNDER_SPEC,
        context=NO_SHARING_CONTEXT, guidance=guidance, results=results,
    )
    assert any("must pick the simplest design" in item for item in violations)


def test_underpowered_without_sharing_prefers_cuped_with_pre_period_data():
    powers = {"user_level": 0.10, "cuped": 0.20, "switchback": 0.18}
    context = {
        **P2_CONTEXT,
        "pre_period_data": True,
        "user_text": "Customers don't share anything.",
    }
    results, guidance = _underpowered_guidance(powers, context=context)
    assert guidance["has_sharing_evidence"] is False
    choice = choose_design(results, pre_period_data=True, guidance=guidance)
    assert choice.design == "cuped"
    rec = fallback_recommendation(
        UNDER_SPEC, results, context=context, guidance=guidance
    )
    assert rec.design == "cuped"
    assert card_rule_violations(
        _as_parsed(rec), designs=list(powers), spec=UNDER_SPEC,
        context=context, guidance=guidance, results=results,
    ) == []


def test_sharing_evidence_keeps_the_power_ranking_when_underpowered():
    powers = {"user_level": 0.10, "switchback": 0.18, "geo": 0.04}
    results, guidance = _underpowered_guidance(powers, context=SHARING_CONTEXT)
    assert guidance["has_sharing_evidence"] is True
    choice = choose_design(results, pre_period_data=None, guidance=guidance)
    assert choice.design == "switchback"
    rec = fallback_recommendation(
        UNDER_SPEC, results, context=SHARING_CONTEXT, guidance=guidance
    )
    assert rec.design == "switchback"
    assert "no shared resource" not in rec.why
