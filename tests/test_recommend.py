"""Offline tests for the Recommend step (no network, fake OpenAI-style client)."""

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from experiment_flight_sim import RoutingLog
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.recommend import (
    REVIEW_SYSTEM_PROMPT,
    Recommendation,
    ReviewResult,
    build_messages,
    build_review_messages,
    cuped_power_eligible,
    fallback_recommendation,
    parse_recommendation,
    parse_review,
    recommend,
    review_recommendation,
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


VALID = {
    "recommended_design": "switchback",
    "title": "Take turns by city, switching every 7 days",
    "why": "Taking turns keeps the answer close to the real effect.",
    "do": ["fix the end date in advance", "skip the first day after each switch"],
    "check": "the split of cities is close to 50/50",
    "remaining_risks": ["carryover"],
}


def test_parse_recommendation_accepts_valid_payload():
    parsed = parse_recommendation(VALID, ["user_level", "switchback"])

    assert parsed["recommended_design"] == "switchback"
    assert parsed["title"] == "Take turns by city, switching every 7 days"
    assert parsed["why"] == "Taking turns keeps the answer close to the real effect."
    assert parsed["do"] == ["fix the end date in advance", "skip the first day after each switch"]
    assert parsed["check"] == "the split of cities is close to 50/50"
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
    "check": "old app versions cannot load the new checkout",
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
        context={"pre_period_data": True},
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
    context = {"pre_period_data": True}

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
