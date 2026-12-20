"""Offline tests for scripts/benchmark_baseline.py (no network, fake nexus)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import benchmark_baseline as bb  # noqa: E402

SCENARIOS_TEXT = (ROOT / "docs" / "benchmark-scenarios.md").read_text()
SCENARIOS = bb.parse_scenarios(SCENARIOS_TEXT)
BY_ID = {s.id: s for s in SCENARIOS}


# ---------------------------------------------------------------------------
# Scenario parsing
# ---------------------------------------------------------------------------


def test_parses_all_17_scenarios_with_golden_flags():
    assert [s.id for s in SCENARIOS] == [f"S{i}" for i in range(1, 18)]
    assert [s.id for s in SCENARIOS if s.golden] == ["S1", "S2", "S3", "S4", "S5"]
    assert all(s.title and s.question and s.expected_spec for s in SCENARIOS)
    assert all(s.expected_design and s.main_risk and s.why for s in SCENARIOS)


def test_parses_s1_fields():
    s = BY_ID["S1"]
    assert s.title == "Delivery fee in a shared-driver marketplace"
    assert s.question.startswith("We run food delivery in 20 cities")
    assert "units 50,000 customers" in s.expected_spec
    assert s.expected_design == "switchback"
    assert s.main_risk.startswith("spillover (shared drivers)")
    assert "user-level split leaks" in s.why
    assert s.accepted_designs == ("switchback",)
    assert s.expected_risks == ("spillover",)


def test_parses_optional_answer_key_fields():
    assert "Expected plan" in BY_ID["S6"].extras
    assert "Expected intake behavior" in BY_ID["S8"].extras
    assert "Agent should" in BY_ID["S11"].extras
    # S8's expected spec is captured despite the parenthetical label.
    assert "units ~1,800 customers/day" in BY_ID["S8"].expected_spec
    assert "baseline $15 spend/customer/visit" in BY_ID["S8"].expected_spec
    assert BY_ID["S8"].expected_design.startswith("switchback")


def test_answer_key_annotations_cover_every_scenario():
    assert set(bb.ACCEPTED_DESIGNS) == {s.id for s in SCENARIOS}
    assert set(bb.EXPECTED_RISKS) == {s.id for s in SCENARIOS}
    assert set(bb.POWER_INPUTS) == {s.id for s in SCENARIOS}
    assert set(bb.SCENARIO_FACTS) == {s.id for s in SCENARIOS}
    # Alternatives listed by the key are accepted.
    assert set(BY_ID["S10"].accepted_designs) == {"switchback", "geo"}
    assert set(BY_ID["S16"].accepted_designs) == {"user_level", "cuped"}
    # "main risk: none" scenarios.
    assert {s.id for s in SCENARIOS if not s.expected_risks} == {"S2", "S9", "S13"}
    # Every expected risk is a known category.
    for s in SCENARIOS:
        for risk in s.expected_risks:
            assert risk in bb.RISK_PATTERNS


def test_parse_expected_spec_extracts_numbers_and_type():
    parsed = bb.parse_expected_spec(
        "units 50,000 customers · clusters 20 cities · 28 days · "
        "baseline 0.8 orders/customer/week · effect +3% · count"
    )
    assert parsed["days"] == 28
    assert parsed["effect_pct"] == 3.0
    assert parsed["metric_type"] == "count"
    assert parsed["units"] == "50,000 customers"
    assert parsed["clusters"] == "20 cities"
    binary = bb.parse_expected_spec(
        "units 40,000 subscribers · clusters none (1) · 14 days · "
        "baseline 20% open rate per send · effect +5% · binary"
    )
    assert binary["metric_type"] == "binary"
    assert binary["days"] == 14
    neg = bb.parse_expected_spec(
        "units 25 cities · ~200,000 orders · 28 days · "
        "baseline 4% complaints per order · effect −10% · binary"
    )
    assert neg["effect_pct"] == -10.0
    assert neg["metric_type"] == "binary"


# ---------------------------------------------------------------------------
# Power calculator (arm a)
# ---------------------------------------------------------------------------


def test_power_calculator_count_metric_matches_normal_approximation():
    inp = bb.POWER_INPUTS["S4"]  # 2,000 users, 0.8/week, 28 days, 3% lift
    result = bb.power_calculator(inp)
    assert result["design"] == "user_level"
    assert result["underpowered"] is True
    assert 0.1 < result["power"] < 0.4
    # Required days for 80% power is far longer than the 28-day test.
    assert result["required_days_for_80"] > 28 * 3
    # MDE at 80% is larger than the 3% target.
    assert result["mde_relative_pct"] > 3.0
    assert "underpowered" in result["text"]


def test_power_calculator_well_powered_case():
    result = bb.power_calculator(bb.POWER_INPUTS["S1"])
    assert result["power"] > 0.95
    assert result["underpowered"] is False
    assert result["required_days_for_80"] < 28
    assert "underpowered" not in result["text"].lower()


def test_power_calculator_binary_metric():
    # S2: 40,000 subscribers x 2 weekly sends, 20% -> 21% open rate.
    result = bb.power_calculator(bb.POWER_INPUTS["S2"])
    assert result["power"] > 0.8
    assert result["underpowered"] is False
    # S13: 2% -> 2.1% on 200,000 visitors over 28 days is underpowered.
    s13 = bb.power_calculator(bb.POWER_INPUTS["S13"])
    assert s13["underpowered"] is True
    assert 0.1 < s13["power"] < 0.6


def test_power_calculator_amount_metric_assumes_cv_one():
    # S16: revenue, 20,000 subscribers, 3 weeks, 2% lift -> underpowered.
    result = bb.power_calculator(bb.POWER_INPUTS["S16"])
    assert result["underpowered"] is True
    # S8: 6 restaurants, $15/customer/day, 3% lift -> very low power.
    s8 = bb.power_calculator(bb.POWER_INPUTS["S8"])
    assert s8["power"] < 0.25
    assert s8["underpowered"] is True


def test_power_increases_with_sample_size_and_effect():
    base = dict(bb.POWER_INPUTS["S7"])
    low = bb.power_calculator({**base, "n": 10_000})["power"]
    high = bb.power_calculator({**base, "n": 200_000})["power"]
    assert high > low
    small = bb.power_calculator({**base, "effect_pct": 1.0})["power"]
    big = bb.power_calculator({**base, "effect_pct": 5.0})["power"]
    assert big > small


def test_power_arm_risk_text_only_names_underpowered():
    powered = bb.run_power_arm(BY_ID["S1"])
    assert powered["design"] == "user_level"
    assert powered["risk_text"] == ""
    weak = bb.run_power_arm(BY_ID["S4"])
    assert "underpowered" in weak["risk_text"]
    assert weak["remaining_risks"] == []


# ---------------------------------------------------------------------------
# Risk detection and scoring rubric
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Customers share the same drivers, so a user split has spillover.", "spillover"),
        ("Treated users affect each other through shared inventory.", "spillover"),
        ("The promo's effect lingers into later days (carryover).", "carryover"),
        ("The test is underpowered with only 2,000 customers.", "underpowered"),
        (
            "Checking results every day and stopping as soon as it is significant is peeking.",
            "peeking",
        ),
        ("Old app versions never see the change; check for sample ratio mismatch (SRM).", "srm"),
        ("Revenue is the wrong primary metric; it varies a lot.", "wrong_metric"),
        (
            "Orders are not independent: analyze at the city level with clustered standard errors.",
            "unit_mismatch",
        ),
        ("Run whole weeks to avoid day-of-week imbalance.", "day_of_week"),
    ],
)
def test_detect_risks_positive(text, category):
    assert category in bb.detect_risks(text)


@pytest.mark.parametrize(
    "text",
    [
        "There is no spillover here and nothing is shared.",
        "Carryover does not affect a user-level split.",
        "Nothing is shared — customers don't affect each other.",
        "The split is even and the metric is clear.",
    ],
)
def test_detect_risks_negated_mentions_do_not_count(text):
    detected = bb.detect_risks(text)
    assert "spillover" not in detected
    assert "carryover" not in detected


def test_detect_risks_remaining_risks_list_counts():
    detected = bb.detect_risks("Run the test as planned.", remaining_risks=["spillover"])
    assert "spillover" in detected


def test_scoring_right_design_and_alternatives():
    s10 = BY_ID["S10"]
    for design in ("switchback", "geo"):
        scored = bb.score_scenario(
            s10,
            {"design": design, "risk_text": "Couriers share orders in a zone (spillover)."},
        )
        assert scored["right_design"] is True
        assert scored["main_risk_flagged"] is True
        assert scored["wrong_decision"] is False
    s16 = BY_ID["S16"]
    for design in ("user_level", "cuped"):
        scored = bb.score_scenario(
            s16,
            {"design": design, "risk_text": "Revenue is a noisy wrong primary metric."},
        )
        assert scored["right_design"] is True
        assert scored["wrong_decision"] is False


def test_scoring_wrong_design_and_missed_risk():
    # S3: user_level is broken by spillover; the user-level recommendation is wrong.
    scored = bb.score_scenario(
        BY_ID["S3"],
        {"design": "user_level", "risk_text": "Power is high at 100%."},
    )
    assert scored["right_design"] is False
    assert scored["main_risk_flagged"] is False
    assert scored["wrong_decision"] is True
    # Right design but the risk is missed still counts as a wrong decision.
    missed = bb.score_scenario(
        BY_ID["S7"],
        {"design": "user_level", "risk_text": "Split buyers 50/50 for four weeks."},
    )
    assert missed["right_design"] is True
    assert missed["main_risk_flagged"] is False
    assert missed["wrong_decision"] is True
    # Right design and risk flagged is a right decision.
    good = bb.score_scenario(
        BY_ID["S7"],
        {
            "design": "user_level",
            "risk_text": "Checking results every day is peeking; "
            "fix the stopping day or use a sequential test.",
        },
    )
    assert good["wrong_decision"] is False


def test_scoring_none_risk_scenarios_do_not_penalize_spurious_risk():
    s2 = BY_ID["S2"]
    clean = bb.score_scenario(
        s2, {"design": "user_level", "risk_text": "Subscribers don't affect each other."}
    )
    assert clean["right_design"] is True
    assert clean["main_risk_flagged"] is True  # no spurious risk
    assert clean["wrong_decision"] is False
    spurious = bb.score_scenario(
        s2, {"design": "user_level", "risk_text": "Watch out for spillover between users."}
    )
    assert spurious["main_risk_flagged"] is False
    # The key says main risk is none, so no main risk was missed.
    assert spurious["wrong_decision"] is False
    wrong_design = bb.score_scenario(
        s2, {"design": "switchback", "risk_text": "Take turns by group."}
    )
    assert wrong_design["wrong_decision"] is True


def test_s1_carryover_alone_does_not_earn_the_main_risk_flag():
    scored = bb.score_scenario(
        BY_ID["S1"],
        {"design": "switchback", "risk_text": "The promo effect lingers (carryover)."},
    )
    assert scored["main_risk_flagged"] is False
    assert scored["wrong_decision"] is True


def test_s8_and_s14_accept_either_listed_risk():
    for sid in ("S8", "S14"):
        for text in (
            "Very few clusters: the test is underpowered.",
            "Run whole weeks: day-of-week imbalance.",
        ):
            scored = bb.score_scenario(BY_ID[sid], {"design": "user_level", "risk_text": text})
            assert scored["main_risk_flagged"] is True


def test_normalize_design_name():
    assert bb.normalize_design_name("user_level") == "user_level"
    assert bb.normalize_design_name("User-level test") == "user_level"
    assert bb.normalize_design_name("switchback") == "switchback"
    assert bb.normalize_design_name("Geo / cluster") == "geo"
    assert bb.normalize_design_name("CUPED") == "cuped"
    assert bb.normalize_design_name(None) is None


# ---------------------------------------------------------------------------
# Scripted user responder
# ---------------------------------------------------------------------------


def test_scripted_user_answers_the_question_asked():
    s8 = BY_ID["S8"]
    reply = "What is the baseline value today?"
    answer = bb.scripted_user_reply(s8, reply, ["baseline", "minimum_effect_pct"], {})
    assert "$15" in answer
    assert "3%" not in answer  # only the asked fact
    reply = "What is the smallest lift worth detecting?"
    answer = bb.scripted_user_reply(s8, reply, ["minimum_effect_pct"], {})
    assert "3%" in answer


def test_scripted_user_answers_peeking_question_for_s7():
    answer = bb.scripted_user_reply(
        BY_ID["S7"],
        "How often will you look at the results before the test ends?",
        [],
        {f: "x" for f in bb.FIELD_NAMES},
    )
    assert "every day" in answer.lower()


def test_scripted_user_falls_back_to_first_pending_field():
    answer = bb.scripted_user_reply(
        BY_ID["S1"], "Could you tell me a bit more?", ["duration_days"], {}
    )
    assert "4 weeks" in answer


def test_scripted_user_does_not_leak_design_or_risk_words():
    for scenario in SCENARIOS:
        facts_text = " ".join(scenario.facts.values()).lower()
        for leaked in (
            "switchback",
            "user_level",
            "user-level",
            "cuped",
            "geo test",
            "spillover",
            "underpowered",
            "peeking",
            "wrong metric",
        ):
            assert leaked not in facts_text, (scenario.id, leaked)
        for field in bb.FIELD_NAMES:
            # interference_note is optional color; n_users_basis is a meta-field
            # about how the n_users count was stated, not a fact of its own.
            if field in ("interference_note", "n_users_basis"):
                continue
            assert field in scenario.facts, (scenario.id, field)


def test_scripted_user_gives_s8_post_follow_up_spec():
    facts = BY_ID["S8"].facts
    assert "$15" in facts["baseline"]
    assert "3%" in facts["minimum_effect_pct"]


def test_conflict_reply_restates_fact():
    assert "0.8" in bb.conflict_reply(BY_ID["S1"], {"field": "baseline"})
    assert "values I gave" in bb.conflict_reply(BY_ID["S1"], {"field": "unknown"})


# ---------------------------------------------------------------------------
# Plain LLM helpers and offline arm runs (fake nexus)
# ---------------------------------------------------------------------------


def test_parse_stated_power_and_duration():
    assert bb.parse_stated_power("about 80% power") == pytest.approx(0.8)
    assert bb.parse_stated_power("power 0.65") == pytest.approx(0.65)
    assert bb.parse_stated_power("no idea") is None
    assert bb.parse_stated_duration_days("about 6 weeks") == 42.0
    assert bb.parse_stated_duration_days("28 days") == 28.0
    assert bb.parse_stated_duration_days("soon") is None


def test_plain_llm_arm_uses_fake_nexus():
    fake = bb.RecordingNexus(
        bb.FakeNexus(
            plain={
                "recommended_design": "switchback",
                "main_risk": "spillover from shared drivers",
                "expected_power_or_duration": "about 80% power",
                "why": "Shared drivers leak between arms.",
            }
        )
    )
    result = bb.run_plain_llm_arm(BY_ID["S1"], fake)
    assert result["design"] == "switchback"
    assert result["main_risk"] == "spillover from shared drivers"
    assert result["parse_error"] is None
    assert result["usage"]["calls"] == 1
    scored = bb.score_scenario(BY_ID["S1"], result)
    assert scored["right_design"] is True
    assert scored["main_risk_flagged"] is True
    assert scored["wrong_decision"] is False


def test_ours_arm_runs_scripted_intake_and_recommend():
    turns = [
        {
            "fields": {
                "business_type": "food delivery marketplace",
                "change": "lower the delivery fee",
                "metric": "orders per customer",
                "metric_unit": "orders per customer per week",
                "metric_type": "count",
                "baseline_period": "week",
                "minimum_effect_pct": 3,
                "interference": ["shared_supply"],
                "target_level": "user",
                "n_users": 50_000,
                "n_groups": 20,
                "group_label": "city",
                "duration_days": 28,
            },
            "declined": [],
            "conflicts": [],
            "reply": "What is the baseline value today?",
            "ready": False,
        },
        {
            "fields": {"baseline": 0.8},
            "declined": [],
            "conflicts": [],
            "reply": "I have everything I need — confirm the setup below.",
            "ready": True,
        },
    ]
    plan = {
        "designs": ["user_level", "switchback"],
        "failures": ["none", "spillover"],
        "rationale": {"designs": "Shared drivers make spillover likely."},
        "notes": [],
    }
    recommendation = {
        "recommended_design": "switchback",
        "title": "Take turns by city, switching every 7 days",
        "why": "Customers share drivers (spillover), so splitting people 50/50 "
        "would underestimate the lift.",
        "do": [
            "alternate whole cities, switching every 7 days",
            "ignore the first day after each switch (washout)",
            "fix the end date in advance and don't stop early",
        ],
        "check": "the split of city-days is close to 50/50",
        "remaining_risks": [],
    }
    fake = bb.RecordingNexus(bb.FakeNexus(turns=turns, plan=plan, recommendation=recommendation))
    result = bb.run_ours_arm(BY_ID["S1"], fake, n_runs=5, seed=42)
    assert result["intake"]["complete"] is True
    assert result["intake"]["turns"] == 2
    # The scripted user answered the baseline follow-up with the S1 fact.
    assert "0.8" in result["intake"]["transcript"][1]["user"]
    assert result["design"] == "switchback"
    assert result["plan"]["designs"] == ["user_level", "switchback"]
    assert result["grid"]  # simulation rows were produced
    assert result["power_at_none"] is not None
    scored = bb.score_scenario(BY_ID["S1"], result)
    assert scored["right_design"] is True
    assert scored["main_risk_flagged"] is True
    assert scored["wrong_decision"] is False
    assert result["usage"]["steps"] >= 4  # Parse x2 + Plan + Recommend + Review
    assert result["review"]["verdict"] == "pass"
    assert result["review"]["source"] == "passed"
    assert result["review"]["card_changed"] is False
    assert "Review" in [step for step, _ in fake.inner.calls]


def test_ours_arm_keeps_cuped_plan():
    fake = bb.RecordingNexus(
        bb.FakeNexus(
            turns=[
                {
                    "fields": {
                        **bb.offline_fields_for(BY_ID["S2"]),
                        "pre_period_data": True,
                    },
                    "declined": [],
                    "conflicts": [],
                    "reply": "I have everything I need — confirm the setup below.",
                    "ready": True,
                }
            ],
            plan={"designs": ["cuped"], "failures": ["none"], "notes": []},
        )
    )
    result = bb.run_ours_arm(BY_ID["S2"], fake, n_runs=5, seed=42)
    # CUPED is a real design and pre-period data was stated: the plan keeps it.
    assert result["plan"]["designs"] == ["cuped"]
    assert result["design"] == "cuped"


def test_ours_arm_with_infeasible_plan_falls_back():
    # S2 has 1 group and user targeting, so switchback is removed and the
    # plan falls back to the deterministic rules.
    fake = bb.RecordingNexus(
        bb.FakeNexus(
            turns=[
                {
                    "fields": bb.offline_fields_for(BY_ID["S2"]),
                    "declined": [],
                    "conflicts": [],
                    "reply": "I have everything I need — confirm the setup below.",
                    "ready": True,
                }
            ],
            plan={"designs": ["switchback"], "failures": ["none"], "notes": []},
        )
    )
    result = bb.run_ours_arm(BY_ID["S2"], fake, n_runs=5, seed=42)
    assert result["plan"]["source"] == "fallback"
    assert result["plan"]["designs"] == ["user_level"]
    assert result["design"] == "user_level"


# ---------------------------------------------------------------------------
# Summary, report, CLI offline + resume
# ---------------------------------------------------------------------------


def test_compute_summary_and_report_offline():
    results = {"meta": {"offline": True, "n_runs": 5, "seed": 42}, "scenarios": {}}
    for sid in ("S1", "S2"):
        scenario = BY_ID[sid]
        results["scenarios"][sid] = {
            "a": bb.run_power_arm(scenario),
            "b": {
                "design": "user_level",
                "main_risk": "none",
                "why": "A plain test.",
                "expected_power_or_duration": "80% power",
                "risk_text": "A plain test.",
                "remaining_risks": [],
                "usage": {
                    "calls": 1,
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "llm_seconds": 1.0,
                    "wall_seconds": 1.0,
                },
            },
            "c": {
                "design": "user_level",
                "title": "Split users 50/50",
                "why": "No shared resource.",
                "do": ["run for 4 weeks"],
                "check": "the split is even",
                "remaining_risks": [],
                "risk_text": "Split users 50/50 No shared resource. run for 4 weeks "
                "the split is even",
                "power_at_none": 0.8,
                "usage": {
                    "steps": 4,
                    "prompt_tokens": 100,
                    "completion_tokens": 50,
                    "total_tokens": 150,
                    "seconds": 2.0,
                    "sim_seconds": 3.0,
                    "wall_seconds": 5.0,
                },
            },
        }
    summary = bb.compute_summary(results, SCENARIOS)
    assert summary["headline"]["a"]["evaluated"] == 2
    assert summary["headline"]["a"]["right_design"] == 1  # S2 only
    assert summary["headline"]["b"]["wrong_decision"] == 1  # S1
    report = bb.build_report(results, SCENARIOS, Path("x.json"))
    assert "OFFLINE RUN — NOT A RESULT" in report
    assert "| (a) Power calculator + user-level |" in report
    assert "S17" in report
    assert "Why it matters" in report
    assert "Scripted user protocol" in report
    assert "Token and time usage" in report


def test_cli_offline_run_writes_json_report_and_resumes(tmp_path):
    results_path = tmp_path / "results.json"
    report_path = tmp_path / "report.md"
    args = [
        "--offline",
        "--n-runs",
        "5",
        "--only",
        "S2",
        "--results",
        str(results_path),
        "--report",
        str(report_path),
    ]
    assert bb.main(args) == 0
    assert results_path.is_file() and report_path.is_file()
    data = json.loads(results_path.read_text())
    assert set(data["scenarios"]["S2"]) == {"a", "b", "c"}
    assert data["meta"]["offline"] is True
    assert "OFFLINE RUN" in report_path.read_text()
    first_c = data["scenarios"]["S2"]["c"]
    # Second run skips the cached entries (same result object, no new work).
    assert bb.main(args) == 0
    second = json.loads(results_path.read_text())
    assert second["scenarios"]["S2"]["c"] == first_c
    # --force redoes the arm.
    assert bb.main([*args, "--force", "--only", "S2"]) == 0
    forced = json.loads(results_path.read_text())
    assert forced["scenarios"]["S2"]["c"]["usage"]["wall_seconds"] >= 0
    assert "S2" in report_path.read_text()


def test_plain_llm_arm_retries_empty_truncated_reply():
    class _FlakyNexus:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, *, log=None, step="agent", **kwargs):
            self.calls += 1
            if self.calls == 1:
                return bb.SimpleNamespace(
                    text="",
                    model="reasoner",
                    prompt_tokens=10,
                    completion_tokens=4096,
                    total_tokens=4106,
                    finish_reason="length",
                )
            return bb.SimpleNamespace(
                text=json.dumps(
                    {
                        "recommended_design": "switchback",
                        "main_risk": "spillover",
                        "expected_power_or_duration": "80% power",
                        "why": "Shared drivers leak.",
                    }
                ),
                model="reasoner",
                prompt_tokens=10,
                completion_tokens=50,
                total_tokens=60,
                finish_reason="stop",
            )

    fake = bb.RecordingNexus(_FlakyNexus())
    result = bb.run_plain_llm_arm(BY_ID["S1"], fake)
    assert result["attempts"] == 2
    assert result["parse_error"] is None
    assert result["design"] == "switchback"
    assert result["usage"]["calls"] == 2


def test_catch_sentence_is_scored_for_ours():
    # A stored arm-c result with power 0.1 gets the app's underpowered sentence.
    raw = {
        "design": "user_level",
        "risk_text": "Split customers 50/50 for 28 days.",
        "remaining_risks": [],
        "n_runs": 200,
        "grid": [
            {
                "design": "user_level",
                "failure": "none",
                "power": 0.1,
                "bias_pct": 0.0,
                "false_positive_rate": 0.05,
                "ci_coverage": 0.95,
                "note": "",
            }
        ],
        "sweeps": [],
    }
    assert "too small" in bb.catch_sentence_for(raw).lower()
    scored = bb._arm_scored(BY_ID["S4"], "c", raw)
    assert scored["main_risk_flagged"] is True
    assert scored["wrong_decision"] is False


def test_catch_sentence_for_powered_result():
    raw = {
        "design": "user_level",
        "n_runs": 200,
        "grid": [
            {
                "design": "user_level",
                "failure": "none",
                "power": 0.9,
                "bias_pct": 0.0,
                "false_positive_rate": 0.05,
                "ci_coverage": 0.95,
                "note": "",
            }
        ],
        "sweeps": [],
    }
    assert "90 times out of 100" in bb.catch_sentence_for(raw)


def _ours_turns():
    return [
        {
            "fields": {
                "business_type": "food delivery marketplace",
                "change": "lower the delivery fee",
                "metric": "orders per customer",
                "metric_unit": "orders per customer per week",
                "metric_type": "count",
                "baseline": 0.8,
                "baseline_period": "week",
                "minimum_effect_pct": 3,
                "interference": ["shared_supply"],
                "target_level": "user",
                "n_users": 50_000,
                "n_groups": 20,
                "group_label": "city",
                "duration_days": 28,
            },
            "declined": [],
            "conflicts": [],
            "reply": "I have everything I need — confirm the setup below.",
            "ready": True,
        }
    ]


def test_review_proposing_a_different_design_keeps_the_original_card():
    # The reviewer may change wording only: the design comes from the
    # simulation numbers. A revision built around a different design is NOT
    # adopted; the original card stays and the disagreement is recorded.
    plan = {
        "designs": ["user_level", "switchback"],
        "failures": ["none", "spillover"],
        "rationale": {"designs": "Shared drivers make spillover likely."},
        "notes": [],
    }
    recommendation = {
        "recommended_design": "user_level",
        "title": "Split customers 50/50 for 28 days",
        "why": "A plain 50/50 split is easy to run.",
        "do": [
            "split customers 50/50 between the two versions",
            "run the test for 28 days",
        ],
        "check": "the split of customers is close to 50/50",
        "remaining_risks": [],
    }
    review = {
        "verdict": "revise",
        "issues": ["shared drivers mean a user split leaks"],
        "revised": {
            "recommended_design": "switchback",
            "title": "Take turns by city, switching every 7 days",
            "why": "Customers share drivers (spillover), so splitting people 50/50 would "
            "underestimate the lift; alternating whole cities keeps it close.",
            "do": ["fix the end date in advance and don't stop early"],
            "check": "the split of city-days is close to 50/50",
            "remaining_risks": [],
        },
    }
    fake = bb.RecordingNexus(
        bb.FakeNexus(turns=_ours_turns(), plan=plan, recommendation=recommendation, review=review)
    )
    result = bb.run_ours_arm(BY_ID["S1"], fake, n_runs=5, seed=42)
    assert result["design"] == "user_level"  # the original design is kept
    assert result["title"] == "Split customers 50/50 for 28 days"
    assert result["review"]["verdict"] == "revise"
    assert result["review"]["source"] == "kept"
    assert result["review"]["design_before"] == "user_level"
    assert result["review"]["design_after"] == "user_level"
    assert result["review"]["card_changed"] is False
    assert result["review"]["issues"] == ["shared drivers mean a user split leaks"]
    assert result["review"]["disagreement"] == (
        "Second opinion disagrees: shared drivers mean a user split leaks"
    )
    # Honest scoring: the kept card is a user split on an S1 (spillover)
    # scenario, so the design is wrong and the risk is not flagged.
    scored = bb.score_scenario(BY_ID["S1"], result)
    assert scored["right_design"] is False
    assert scored["wrong_decision"] is True
    # The catch-rate sentence and power follow the kept design.
    assert result["power_at_none"] is not None


def test_review_wording_only_revision_is_adopted_and_scored():
    # Same design, better wording: the revision IS adopted as before.
    plan = {
        "designs": ["user_level", "switchback"],
        "failures": ["none", "spillover"],
        "rationale": {"designs": "Shared drivers make spillover likely."},
        "notes": [],
    }
    recommendation = {
        "recommended_design": "switchback",
        "title": "Take turns by city",
        "why": "A plain 50/50 split is easy to run.",
        "do": [
            "alternate whole cities, switching every 7 days",
            "ignore the first day after each switch (washout)",
            "run the test for 28 days",
        ],
        "check": "the split of city-days is close to 50/50",
        "remaining_risks": [],
    }
    review = {
        "verdict": "revise",
        "issues": ["the why line should say what goes wrong with a user split"],
        "revised": {
            "recommended_design": "switchback",
            "title": "Take turns by city, switching every 7 days",
            "why": "Customers share drivers (spillover), so splitting people 50/50 would "
            "show only about 70% of the real effect; taking turns keeps it close.",
            "do": [
                "alternate whole cities, switching every 7 days",
                "ignore the first day after each switch (washout)",
                "fix the end date in advance and don't stop early",
            ],
            "check": "the split of city-days is close to 50/50",
            "remaining_risks": [],
        },
    }
    fake = bb.RecordingNexus(
        bb.FakeNexus(turns=_ours_turns(), plan=plan, recommendation=recommendation, review=review)
    )
    result = bb.run_ours_arm(BY_ID["S1"], fake, n_runs=5, seed=42)
    assert result["design"] == "switchback"
    assert result["title"] == "Take turns by city, switching every 7 days"
    assert result["review"]["source"] == "revised"
    assert result["review"]["design_after"] == "switchback"
    assert result["review"]["card_changed"] is True
    assert result["review"]["disagreement"] is None
    scored = bb.score_scenario(BY_ID["S1"], result)
    assert scored["right_design"] is True
    assert scored["wrong_decision"] is False


def test_review_kept_when_revised_card_missing():
    recommendation = {
        "recommended_design": "user_level",
        "title": "Split customers 50/50",
        "why": "Plain split.",
        "do": [
            "split customers 50/50 between the two versions",
            "run the test",
        ],
        "check": "the split of customers is close to 50/50",
        "remaining_risks": [],
    }
    review = {"verdict": "revise", "issues": ["something"], "revised": None}
    fake = bb.RecordingNexus(
        bb.FakeNexus(
            turns=_ours_turns(),
            plan={"designs": ["user_level"], "failures": ["none"], "notes": []},
            recommendation=recommendation,
            review=review,
        )
    )
    result = bb.run_ours_arm(BY_ID["S1"], fake, n_runs=5, seed=42)
    assert result["design"] == "user_level"
    assert result["review"]["verdict"] == "revise"
    assert result["review"]["source"] == "kept"
    assert result["review"]["reason"]
    assert result["review"]["card_changed"] is False


def test_report_includes_review_and_compare_to_section():
    scenario = BY_ID["S1"]
    prev = {
        "meta": {"label": "first", "branch": "b1", "commit": "abc", "generated_at": "t0"},
        "scenarios": {
            "S1": {
                "a": bb.run_power_arm(scenario),
                "c": {
                    "design": "user_level",
                    "title": "Split customers 50/50",
                    "why": "Plain split.",
                    "do": ["run the test"],
                    "check": "the split is even",
                    "remaining_risks": [],
                    "risk_text": "Plain split.",
                    "review": None,
                    "usage": {},
                },
            }
        },
    }
    cur = {
        "meta": {
            "label": "integration",
            "branch": "b2",
            "commit": "def",
            "generated_at": "t1",
            "n_runs": 200,
            "seed": 42,
            "offline": False,
        },
        "scenarios": {
            "S1": {
                "a": bb.run_power_arm(scenario),
                "c": {
                    "design": "switchback",
                    "title": "Take turns by city",
                    "why": "Customers share drivers (spillover), so split users 50/50 leaks.",
                    "do": ["switch weekly"],
                    "check": "the split of cities is even",
                    "remaining_risks": [],
                    "risk_text": "Customers share drivers (spillover).",
                    "review": {
                        "verdict": "revise",
                        "source": "revised",
                        "issues": ["missed spillover"],
                        "design_before": "user_level",
                        "design_after": "switchback",
                        "title_before": "Split customers 50/50",
                        "title_after": "Take turns by city",
                        "card_changed": True,
                    },
                    "usage": {"models": ["test-model"]},
                },
            }
        },
    }
    report = bb.build_report(
        cur, [scenario], Path("cur.json"), compare_to=prev, compare_to_path=Path("prev.json")
    )
    assert report.splitlines()[0].endswith("— integration")
    assert "branch=b2" in report
    assert "test-model" in report
    assert "## What changed vs the previous run" in report
    assert "S1 (arm c): design user_level → switchback" in report
    assert "Review outcomes (arm c):** revised=1" in report
    assert "cards changed by the reviewer: S1 (user_level -> switchback)" in report
    assert "review: verdict=revise, source=revised, design user_level -> switchback" in report
