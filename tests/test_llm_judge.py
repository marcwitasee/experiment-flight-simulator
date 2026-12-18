"""Offline tests for the LLM-judge benchmark cross-check (fake nexus, no network)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import llm_judge_benchmark as judge  # noqa: E402
from benchmark_baseline import parse_scenarios  # noqa: E402

SCENARIOS_PATH = Path(__file__).resolve().parents[1] / "docs" / "benchmark-scenarios.md"
SCENARIOS = {s.id: s for s in parse_scenarios(SCENARIOS_PATH.read_text())}


class _FakeJudge:
    """Fake nexus: returns a scripted verdict per call and records messages."""

    def __init__(self, verdict: dict | None = None, error: Exception | None = None):
        self.verdict = verdict or {
            "right_design": True,
            "main_risk_flagged": True,
            "reason": "looks right",
        }
        self.error = error
        self.calls: list[dict] = []

    def complete(self, messages, *, step="agent", log=None, **kwargs):
        self.calls.append({"step": step, "messages": messages, "kwargs": kwargs})
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            text=json.dumps(self.verdict),
            model="fake-judge",
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
        )


def _raw_arm(arm: str) -> dict:
    if arm == "a":
        return {
            "design": "user_level",
            "text": "Standard two-sample power calculation at the user level. Power: 100%.",
            "risk_text": "",
            "remaining_risks": [],
        }
    if arm == "b":
        return {
            "design": "user_level",
            "recommended_design": "user_level",
            "main_risk": "Spillover through shared couriers could dilute the effect.",
            "why": "User-level is well powered.",
            "expected_power_or_duration": "High power.",
            "risk_text": "Spillover through shared couriers could dilute the effect.",
            "remaining_risks": [],
        }
    return {
        "design": "switchback",
        "title": "Take turns by city, switching every 7 days",
        "why": (
            "Couriers are shared, so splitting people shows only "
            "**about 70% of the real effect**."
        ),
        "do": ["fix the end date in advance"],
        "check": "the split of cities is close to 50/50",
        "remaining_risks": ["spillover"],
        "catch_sentence": "Catches a real effect of your size 88 times out of 100.",
        "risk_text": "Couriers are shared...",
    }


# --------------------------------------------------------------- candidate text
def test_candidate_text_for_each_arm():
    a = judge.candidate_text("a", _raw_arm("a"))
    assert "power calculation at the user level" in a
    assert "Recommended design" not in a

    b = judge.candidate_text("b", _raw_arm("b"))
    assert "Recommended design: user_level" in b
    assert "Main risk named: Spillover" in b
    assert "Expected power or duration: High power." in b
    assert "Why: User-level is well powered." in b

    c = judge.candidate_text("c", _raw_arm("c"))
    assert "Title: Take turns by city, switching every 7 days" in c
    assert "Do:\n- fix the end date in advance" in c
    assert "Check before trusting results: the split of cities is close to 50/50" in c
    assert "Remaining risks (metadata): spillover" in c
    assert "Catch-rate sentence shown with the card: Catches a real effect" in c

    assert judge.candidate_text("c", {}) == ""
    assert judge.candidate_text("c", None) == ""


# ------------------------------------------------------------------- messages
def test_judge_messages_are_blind_and_include_the_answer_key():
    scenario = SCENARIOS["S1"]
    messages = judge.build_judge_messages(scenario, "c", _raw_arm("c"), "system 2")
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    system = messages[0]["content"]
    user = messages[1]["content"]
    assert "strict, independent grader" in system
    assert '"right_design"' in system and '"main_risk_flagged"' in system
    # Blind: the candidate is labelled only with the blind label; no arm names.
    assert "from system 2" in user
    lowered = (system + user).lower()
    for leak in ("arm (c)", "arm c", "plain llm", "power calculator", "(a)", "(b)"):
        assert leak not in lowered
    assert not re.search(r"\bours\b", lowered)
    # Answer key and question are present.
    assert scenario.question in user
    assert "Expected design: switchback" in user
    assert "Accepted design labels: switchback" in user
    assert "Main risk: spillover" in user
    assert "Candidate recommendation (from system 2):" in user


def test_judge_prompt_explains_no_main_risk_scenarios():
    scenario = SCENARIOS["S2"]
    user = judge.build_judge_messages(scenario, "b", _raw_arm("b"), "system 1")[1]["content"]
    assert "no main risk" in user.lower()
    assert "spurious risk" in user.lower()


def test_blind_labels_are_deterministic_and_distinct():
    first = judge.blind_labels("S1")
    second = judge.blind_labels("S1")
    assert first == second
    assert set(first) == {"a", "b", "c"}
    assert len(set(first.values())) == 3
    assert set(first.values()) <= {"system 1", "system 2", "system 3"}
    # Different scenarios shuffle differently (at least one of the 17 differs).
    assert any(judge.blind_labels(sid) != first for sid in ("S2", "S3", "S4", "S5"))


# -------------------------------------------------------------------- parsing
def test_parse_judge_response_accepts_valid_json():
    parsed = judge.parse_judge_response(
        '{"right_design": false, "main_risk_flagged": true, "reason": " Picked user_level. "}'
    )
    assert parsed == {
        "right_design": False,
        "main_risk_flagged": True,
        "reason": "Picked user_level.",
    }


def test_parse_judge_response_handles_code_fences_and_string_booleans():
    parsed = judge.parse_judge_response(
        '```json\n{"right_design": "true", "main_risk_flagged": "false", "reason": "ok"}\n```'
    )
    assert parsed["right_design"] is True
    assert parsed["main_risk_flagged"] is False


def test_parse_judge_response_rejects_bad_payloads():
    with pytest.raises(ValueError):
        judge.parse_judge_response("not json")
    with pytest.raises(ValueError, match="right_design"):
        judge.parse_judge_response(
            '{"right_design": "maybe", "main_risk_flagged": true, "reason": "x"}'
        )
    with pytest.raises(ValueError, match="reason"):
        judge.parse_judge_response('{"right_design": true, "main_risk_flagged": true}')


# ---------------------------------------------------------------- judging run
def test_judge_one_logs_step_and_usage():
    fake = _FakeJudge()
    scenario = SCENARIOS["S1"]
    entry = judge.judge_one(scenario, "c", _raw_arm("c"), fake, "system 1")

    assert entry["blind_label"] == "system 1"
    assert entry["verdict"]["right_design"] is True
    assert entry["error"] is None
    assert entry["model"] == "fake-judge"
    assert entry["usage"]["total_tokens"] == 120
    assert len(fake.calls) == 1
    assert fake.calls[0]["step"] == "LLM judge"
    assert fake.calls[0]["kwargs"]["response_format"] == {"type": "json_object"}
    assert fake.calls[0]["kwargs"]["max_tokens"] == judge.DEFAULT_MAX_TOKENS


def _s2_arm(arm: str) -> dict:
    """S2 (newsletter, no main risk, expected user_level) with no risk words."""
    if arm == "a":
        return {
            "design": "user_level",
            "text": "Standard two-sample power calculation at the user level. Power: 94%.",
            "risk_text": "",
            "remaining_risks": [],
        }
    if arm == "b":
        return {
            "design": "user_level",
            "recommended_design": "user_level",
            "main_risk": "none",
            "why": "Subscribers do not affect each other, so a user-level split is fine.",
            "expected_power_or_duration": "About 90% power over two weeks.",
            "risk_text": "Subscribers do not affect each other, so a user-level split is fine.",
            "remaining_risks": [],
        }
    return {
        "design": "user_level",
        "title": "Split people 50/50 for 14 days",
        "why": "Subscribers do not affect each other, so splitting people keeps the answer close.",
        "do": ["send the same number of emails to both groups"],
        "check": "both groups are the same size before reading results",
        "remaining_risks": [],
        "catch_sentence": "",
        "risk_text": (
            "Subscribers do not affect each other, so splitting people keeps the answer close."
        ),
    }


def _small_results() -> dict:
    return {
        "scenarios": {
            "S1": {arm: _raw_arm(arm) for arm in ("a", "b", "c")},
            "S2": {arm: _s2_arm(arm) for arm in ("a", "b", "c")},
        }
    }


def test_run_judge_is_resumable_and_records_errors():
    scenarios = [SCENARIOS["S1"], SCENARIOS["S2"]]
    results = _small_results()
    fake = _FakeJudge()
    judged: dict = {"entries": {}}

    judge.run_judge(scenarios, results, fake, judged, arms=("a", "b", "c"))
    assert len(fake.calls) == 6
    assert set(judged["entries"]) == {"S1", "S2"}

    # Second run: everything cached, no new calls.
    judge.run_judge(scenarios, results, fake, judged, arms=("a", "b", "c"))
    assert len(fake.calls) == 6

    # An errored entry is retried only with retry_errors=True.
    judged["entries"]["S1"]["b"] = {"error": "ValueError: boom", "verdict": None}
    judge.run_judge(scenarios, results, fake, judged, arms=("a", "b", "c"))
    assert len(fake.calls) == 6
    judge.run_judge(scenarios, results, fake, judged, arms=("a", "b", "c"), retry_errors=True)
    assert len(fake.calls) == 7
    assert judged["entries"]["S1"]["b"]["error"] is None

    # --force redoes everything.
    judge.run_judge(scenarios, results, fake, judged, arms=("a", "b", "c"), force=True)
    assert len(fake.calls) == 13


def test_run_judge_records_missing_or_failed_arms_without_crashing():
    scenarios = [SCENARIOS["S1"]]
    results = {"scenarios": {"S1": {"a": _raw_arm("a")}}}  # b, c missing
    fake = _FakeJudge(error=RuntimeError("nexus down"))
    judged: dict = {"entries": {}}
    seen: list[tuple[str, str]] = []

    judge.run_judge(
        scenarios, results, fake, judged, arms=("a", "b", "c"),
        on_entry=lambda sid, arm, entry: seen.append((sid, arm)),
    )

    assert seen == [("S1", "a"), ("S1", "b"), ("S1", "c")]
    assert "RuntimeError: nexus down" in judged["entries"]["S1"]["a"]["error"]
    assert "no recommendation" in judged["entries"]["S1"]["b"]["error"]
    assert "no recommendation" in judged["entries"]["S1"]["c"]["error"]


# ----------------------------------------------------------------- comparison
def _judged_for(entries: dict[str, dict[str, dict]]) -> dict:
    return {"entries": entries}


def test_compare_reports_headline_agreement_and_disagreements():
    scenarios = [SCENARIOS["S1"], SCENARIOS["S2"]]
    results = _small_results()
    # S1: arm a keyword says wrong design (user_level) + no spillover flagged;
    #     arm b keyword flags spillover; arm c keyword right.
    # S2 (no main risk): keyword flags spurious risk for all arms (they all
    #     mention spillover in the fake raw text) and design user_level is right.
    entries = {
        "S1": {
            "a": {"verdict": {"right_design": False, "main_risk_flagged": False,
                              "reason": "Picked user_level."}},
            "b": {"verdict": {"right_design": False, "main_risk_flagged": True,
                              "reason": "Picked user_level but named spillover."}},
            "c": {"verdict": {"right_design": True, "main_risk_flagged": True,
                              "reason": "Switchback, spillover named."}},
        },
        "S2": {
            "a": {"verdict": {"right_design": True, "main_risk_flagged": True,
                              "reason": "No spurious risk."}},
            "b": {"verdict": {"right_design": True, "main_risk_flagged": True,
                              "reason": "No spurious risk."}},
            "c": {"verdict": {"right_design": True, "main_risk_flagged": True,
                              "reason": "No spurious risk."}},
        },
    }
    comparison = judge.compare(scenarios, results, _judged_for(entries))
    h = comparison["headline"]
    assert h["a"]["evaluated"] == 2
    assert h["a"]["judge_right_design"] == 1  # S2 right, S1 wrong
    assert h["a"]["judge_wrong"] == 1
    assert h["b"]["judge_right_design"] == 1
    # Wrong decision on a no-main-risk scenario only counts a wrong design, so
    # only S1 (wrong design) is wrong; the S2 spurious risk is reported separately.
    assert h["b"]["judge_wrong"] == 1
    assert h["c"]["agree_both"] == 2  # S1 and S2 both agree on both fields
    assert h["c"]["agree_main_risk"] == 2
    assert comparison["disagreements"] == []

    # Flip S1 arm c's judge risk verdict to create one disagreement.
    entries["S1"]["c"]["verdict"]["main_risk_flagged"] = False
    entries["S1"]["c"]["verdict"]["reason"] = "Did not mention couriers."
    comparison = judge.compare(scenarios, results, _judged_for(entries))
    assert len(comparison["disagreements"]) == 1
    d = comparison["disagreements"][0]
    assert d["scenario"] == "S1" and d["arm"] == "c"
    assert d["fields"] == ["main_risk_flagged"]
    assert d["judge"]["reason"] == "Did not mention couriers."
    assert d["keyword"]["main_risk_flagged"] is True
    assert "Couriers are shared" in d["candidate"]
    assert comparison["headline"]["c"]["agree_both"] == 1
    assert comparison["headline"]["c"]["agree_main_risk"] == 1


def test_compare_counts_judge_errors_without_crashing():
    scenarios = [SCENARIOS["S1"]]
    results = _small_results()
    entries = {
        "S1": {
            "a": {"error": "RuntimeError: boom", "verdict": None},
            "b": {"verdict": {"right_design": True, "main_risk_flagged": True, "reason": "ok"}},
            "c": {"verdict": {"right_design": True, "main_risk_flagged": True, "reason": "ok"}},
        }
    }
    comparison = judge.compare(scenarios, results, _judged_for(entries))
    assert comparison["headline"]["a"]["evaluated"] == 0
    assert comparison["headline"]["a"]["judge_errors"] == 1
    assert comparison["headline"]["b"]["evaluated"] == 1
    row = comparison["by_scenario"]["S1"]["a"]
    assert "boom" in row["judge_error"]


def test_build_report_has_tables_disagreements_and_usage(tmp_path):
    scenarios = [SCENARIOS["S1"], SCENARIOS["S2"]]
    results = _small_results()
    judged = {
        "meta": {"offline": True, "model": "offline-fake", "generated_at": "2026-12-18"},
        "entries": {
            "S1": {
                "a": {"verdict": {"right_design": False, "main_risk_flagged": False,
                                  "reason": "Picked user_level."},
                      "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                "total_tokens": 15, "seconds": 1.0},
                      "model": "fake", "error": None},
                "b": {"verdict": {"right_design": False, "main_risk_flagged": True,
                                  "reason": "Picked user_level, named spillover."},
                      "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                "total_tokens": 15, "seconds": 1.0},
                      "model": "fake", "error": None},
                "c": {"verdict": {"right_design": True, "main_risk_flagged": False,
                                  "reason": "Missed the courier risk."},
                      "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                "total_tokens": 15, "seconds": 1.0},
                      "model": "fake", "error": None},
            },
            "S2": {
                "a": {"verdict": {"right_design": True, "main_risk_flagged": True,
                                  "reason": "ok"},
                      "usage": {}, "model": "fake", "error": None},
                "b": {"verdict": {"right_design": True, "main_risk_flagged": True,
                                  "reason": "ok"},
                      "usage": {}, "model": "fake", "error": None},
                "c": {"verdict": {"right_design": True, "main_risk_flagged": True,
                                  "reason": "ok"},
                      "usage": {}, "model": "fake", "error": None},
            },
        },
    }
    report = judge.build_report(
        scenarios, results, judged, Path("results.json"), Path("judge.json")
    )
    assert "# Benchmark LLM-judge cross-check" in report
    assert "## Headline: LLM judge vs keyword rubric" in report
    assert "## Agreement with the keyword rubric" in report
    assert "## Disagreements" in report
    assert "### S1 · arm (c) — main_risk_flagged" in report
    assert "Missed the courier risk." in report
    assert "## Token usage" in report
    assert "45" in report  # 3 entries x 15 tokens
    assert "results.json" in report and "judge.json" in report

    noted = judge.build_report(
        scenarios, results, judged, Path("results.json"), Path("judge.json"),
        note="Input note: test.",
    )
    assert "Input note: test." in noted
    built = judge.build_report(
        scenarios,
        {"meta": {"label": "integration build", "branch": "b", "commit": "abc"}, **results},
        judged,
        Path("results.json"),
        Path("judge.json"),
    )
    assert "Benchmark build graded: integration build (branch b, commit abc" in built


def test_keyword_verdict_uses_the_benchmark_rubric():
    scenario = SCENARIOS["S1"]
    kw = judge.keyword_verdict(scenario, "c", _raw_arm("c"))
    assert kw["right_design"] is True
    assert kw["main_risk_flagged"] is True
    assert kw["wrong_decision"] is False
    assert judge.keyword_verdict(scenario, "c", None) is None

    wrong = judge.keyword_verdict(scenario, "a", _raw_arm("a"))
    assert wrong["right_design"] is False
    assert wrong["main_risk_flagged"] is False
    assert wrong["wrong_decision"] is True


def test_default_results_path_prefers_integration_json(tmp_path, monkeypatch):
    base = tmp_path / "benchmark-comparison-2026-12-18.json"
    integration = tmp_path / "benchmark-comparison-2026-12-18-integration.json"
    base.write_text("{}")
    monkeypatch.setattr(judge, "RESULTS_CANDIDATES", (integration, base))
    assert judge.default_results_path() == base
    integration.write_text("{}")
    assert judge.default_results_path() == integration
