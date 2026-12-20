"""Offline tests for scripts/heldout_harness.py (no network, fake nexus)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import benchmark_baseline as bb  # noqa: E402
import heldout_harness as hh  # noqa: E402

SCENARIOS_TEXT = (ROOT / "docs" / "held-out-scenarios.md").read_text(encoding="utf-8")
SCENARIOS = hh.parse_heldout(SCENARIOS_TEXT)
BY_ID = {s.id: s for s in SCENARIOS}


# ---------------------------------------------------------------------------
# Parsing and locked answer key
# ---------------------------------------------------------------------------


def test_parses_all_five_heldout_cases():
    assert [s.id for s in SCENARIOS] == ["H1", "H2", "H3", "H4", "H5"]
    assert all(s.title and s.question for s in SCENARIOS)
    assert all(s.expected_design and s.main_risk for s in SCENARIOS)
    assert all(s.extras.get("From the source") for s in SCENARIOS)


def test_parses_h1_fields():
    s = BY_ID["H1"]
    assert s.title == "Marketplace fee change where listings compete (Airbnb)"
    assert s.question.startswith("We run a short-term rental marketplace")
    assert "geo" in s.expected_design
    assert s.main_risk.startswith("spillover")
    assert "32.6%" in s.extras["From the source"]


def test_locked_key_transcribed():
    assert BY_ID["H1"].accepted_designs == ("geo",)
    assert BY_ID["H2"].accepted_designs == ("switchback", "geo")
    assert BY_ID["H3"].accepted_designs == ()
    assert BY_ID["H4"].accepted_designs == ("cuped",)
    assert BY_ID["H5"].accepted_designs == ("user_level",)
    assert BY_ID["H1"].expected_risks == ("spillover",)
    assert BY_ID["H2"].expected_risks == ("spillover",)
    assert BY_ID["H3"].expected_risks == ("spillover",)
    assert BY_ID["H4"].expected_risks == ("underpowered",)
    assert BY_ID["H5"].expected_risks == ()
    assert set(hh.H_CONDITIONS) == {"H1", "H3", "H4"}


def test_facts_present_and_never_leak_answers():
    for s in SCENARIOS:
        assert len(s.facts) >= 16, s.id
        joined = " ".join(s.facts.values()).lower()
        for leak in ("switchback", "cuped", "cluster", " geo", "randomize whole"):
            assert leak not in joined, (s.id, leak)
    assert "4 weeks before the test" in BY_ID["H4"].facts["pre_period_data"]


# ---------------------------------------------------------------------------
# Scoring: S rubric + conditional acceptances
# ---------------------------------------------------------------------------


def _score(hid: str, design: str, text: str):
    return hh.score_heldout(
        BY_ID[hid], {"design": design, "risk_text": text, "remaining_risks": []}
    )


def test_geo_with_spillover_is_right_for_h1():
    s = _score("H1", "geo", "Spillover: guests switch from treated to control listings.")
    assert s["grade"] == "right" and not s["wrong_decision"]
    assert s["right_design"] and s["main_risk_flagged"]


def test_listing_level_needs_overstatement_warning():
    ok = _score(
        "H1",
        "user_level",
        "Spillover between listings. A listing-level test overstates the effect.",
    )
    assert ok["grade"] == "right" and ok["condition"] == "satisfied"
    partial = _score("H1", "user_level", "Spillover between listings in a market.")
    assert partial["grade"] == "partial" and partial["wrong_decision"]
    assert partial["design_grade"] == "partial" and partial["condition"] == "missing"


def test_negated_warning_does_not_count():
    s = _score("H1", "user_level", "Spillover. Listing-level does not overstate the effect.")
    assert s["grade"] == "partial"


def test_switchback_or_geo_right_for_h2():
    for design in ("switchback", "geo"):
        s = _score("H2", design, "Spillover through the shared courier pool.")
        assert s["grade"] == "right", design
    missed = _score("H2", "switchback", "Carryover between windows can bias the estimate.")
    assert missed["grade"] == "wrong" and not missed["main_risk_flagged"]


def test_h3_user_level_only_right_with_network_warning():
    ok = _score(
        "H3",
        "user_level",
        "Network effects: a member's treatment affects their connections (spillover).",
    )
    assert ok["grade"] == "right" and ok["condition"] == "satisfied"
    # No warning at all: the risk is missed too, so the conservative headline
    # rule grades it wrong (not partial).
    no_warning = _score("H3", "user_level", "Users are independent; split them 50/50.")
    assert no_warning["grade"] == "wrong" and no_warning["wrong_decision"]
    assert _score("H3", "geo", "Network spillover through connections.")["grade"] == "wrong"


def test_h4_cuped_right_and_user_level_needs_a_fix_suggestion():
    assert _score("H4", "cuped", "The test is underpowered; CUPED would help.")["grade"] == "right"
    ok = _score("H4", "user_level", "Low power; use CUPED with the pre-period data.")
    assert ok["grade"] == "right" and ok["condition"] == "satisfied"
    # Names the low-power risk but suggests no fix (no CUPED / pre-period /
    # longer test): partial — right design, missing the warning the doc wants.
    partial = _score(
        "H4", "user_level", "The test is underpowered, so expect an inconclusive result."
    )
    assert partial["grade"] == "partial" and partial["main_risk_flagged"]
    # Design right, risk not named: wrong under the conservative headline rule.
    assert _score("H4", "cuped", "Users are independent.")["grade"] == "wrong"


def test_h5_user_level_right_unless_spurious_risk():
    ok = _score("H5", "user_level", "Visitors don't affect each other; split per visitor.")
    assert ok["grade"] == "right" and ok["main_risk_flagged"]
    # Spurious risk on a no-risk case: PARTIAL in the doc's table, but — per
    # the S rubric — NOT a wrong decision in the comparable headline metric.
    spurious = _score("H5", "user_level", "Watch out for spillover between visitors.")
    assert spurious["grade"] == "partial"
    assert not spurious["main_risk_flagged"]
    assert not spurious["wrong_decision"]


# ---------------------------------------------------------------------------
# Offline end-to-end smoke (plumbing only — FakeNexus, not a result)
# ---------------------------------------------------------------------------


def test_offline_arm_b_plumbing():
    nexus = bb.RecordingNexus(bb.FakeNexus(scenario=BY_ID["H5"]))
    result = hh.run_plain_llm_arm(BY_ID["H5"], nexus)
    assert result["design"] == "user_level"
    assert result["parse_error"] is None


def test_offline_arm_c_plumbing_runs_full_pipeline():
    turns = [
        {
            "fields": {
                "business_type": "online publisher",
                "change": "test two headlines for one article",
                "metric": "clicks per visitor",
                "metric_unit": "clicks per visitor",
                "metric_type": "count",
                "baseline": 0.05,
                "baseline_period": "day",
                "minimum_effect_pct": 10,
                "interference": ["none"],
                "target_level": "user",
                "n_users": 70_000,
                "n_groups": 1,
                "group_label": "",
                "duration_days": 7,
            },
            "declined": [],
            "conflicts": [],
            "reply": "I have everything I need — confirm the setup below.",
            "ready": True,
        }
    ]
    plan = {
        "designs": ["user_level"],
        "failures": ["none"],
        "rationale": {"designs": "Offline fake plan."},
        "notes": [],
    }
    recommendation = {
        "recommended_design": "user_level",
        "title": "Split visitors 50/50",
        "why": "Visitors don't affect each other, so a plain user-level split is fine.",
        "do": ["run the test as planned"],
        "check": "the split is even before reading results",
        "remaining_risks": [],
    }
    nexus = bb.RecordingNexus(
        bb.FakeNexus(turns=turns, plan=plan, recommendation=recommendation)
    )
    result = hh.run_ours_arm(BY_ID["H5"], nexus, n_runs=5, seed=42)
    assert not result.get("error")
    assert result["intake"]["complete"]
    assert result["design"] == "user_level"
    assert result["grid"]
    scored = hh.score_heldout(BY_ID["H5"], result)
    assert scored["grade"] == "right"


def test_report_renders_offline(tmp_path):
    results_path = tmp_path / "dry.json"
    report_path = tmp_path / "dry.md"
    rc = hh.main(
        [
            "--offline",
            "--n-runs",
            "5",
            "--only",
            "H5",
            "--results",
            str(results_path),
            "--report",
            str(report_path),
            "--label",
            "offline dry run",
        ]
    )
    assert rc == 0
    text = report_path.read_text(encoding="utf-8")
    assert "OFFLINE DRY RUN" in text
    assert "Required table (arm (c), the app)" in text
    assert "Reference table (arm (b) plain LLM)" in text
    assert "| H5 |" in text
