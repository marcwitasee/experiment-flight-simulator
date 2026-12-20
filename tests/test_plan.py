"""Offline tests for the LLM Plan step (plan.py), using a fake client."""

import json
import subprocess
import sys
from types import SimpleNamespace

from experiment_flight_sim import GRID_FAILURES
from experiment_flight_sim.intake import plan_designs
from experiment_flight_sim.plan import (
    PLAN_FAILURES,
    PLAN_MAX_TOKENS,
    _clip,
    _plain_reason,
    build_messages,
    parse_plan,
    plan,
)

FACTS = {
    "business_type": "food delivery",
    "change": "lower the delivery fee",
    "metric": "orders",
    "metric_unit": "orders per customer per week",
    "metric_type": "count",
    "baseline": 0.8,
    "baseline_period": "week",
    "minimum_effect_pct": 3,
    "interference": ["shared_supply"],
    "interference_note": "couriers shared within a city",
    "target_level": "user",
    "n_users": 50_000,
    "n_groups": 20,
    "group_size": 2_500,
    "group_label": "city",
    "duration_days": 28,
}

MODEL_PLAN = {
    "designs": ["user_level", "switchback"],
    "failures": ["none", "spillover", "carryover"],
    "rationale": {
        "designs": "Couriers are shared, so whole cities switching over time fits.",
        "failures_included": {
            "spillover": "Couriers are shared within a city.",
            "carryover": "A fee change can keep affecting ordering habits.",
        },
        "failures_left_out": {
            "peeking": "Nobody reads results before the end of the test.",
        },
    },
    "notes": ["Carryover is approximated as decaying geometrically."],
}


class _FakeNexus:
    def __init__(self, payload=None, text=None, error=None):
        self.text = text if text is not None else json.dumps(payload or MODEL_PLAN)
        self.error = error
        self.calls = []

    def complete(self, messages, *, log=None, step="agent", response_format=None, **kwargs):
        self.calls.append(
            {"messages": messages, "step": step, "response_format": response_format, **kwargs}
        )
        if self.error is not None:
            raise self.error
        return SimpleNamespace(text=self.text)


def test_plan_calls_model_and_returns_validated_plan():
    fake = _FakeNexus()
    result = plan(FACTS, nexus=fake)
    assert result.source == "model"
    assert result.fallback_reason is None
    assert result.designs == ["user_level", "switchback"]
    assert result.failures == ["none", "spillover", "carryover"]
    assert result.preferred_design == "user_level"
    assert not hasattr(result, "settings")
    assert result.sweeps == ["spillover", "carryover"]  # computed from failures
    assert result.rationale["designs"].startswith("Couriers are shared")
    assert result.rationale["failures_included"]["spillover"].startswith("Couriers")
    assert result.rationale["failures_left_out"]["peeking"].startswith("Nobody")
    assert result.notes == ["Carryover is approximated as decaying geometrically."]
    call = fake.calls[0]
    assert call["step"] == "Plan"
    assert call["response_format"] == {"type": "json_object"}
    assert call["temperature"] == 0.0
    assert call["max_tokens"] == PLAN_MAX_TOKENS


def test_build_messages_includes_facts_and_fixed_library():
    messages = build_messages(FACTS)
    payload = json.loads(messages[1]["content"])
    assert payload["facts"]["interference"] == ["shared_supply"]
    assert payload["facts"]["n_groups"] == 20
    designs = {d["name"]: d["available"] for d in payload["designs"]}
    assert designs["user_level"] is True and designs["switchback"] is True
    assert designs["geo"] is True  # real plug-in is registered now
    # CUPED is real, but only available when the user has pre-period data.
    assert designs["cuped"] is False
    with_data = build_messages({**FACTS, "pre_period_data": True})
    available = {d["name"]: d["available"] for d in json.loads(with_data[1]["content"])["designs"]}
    assert available["cuped"] is True
    assert payload["failures"] == list(PLAN_FAILURES)
    assert "srm" in payload["failures"]
    assert set(payload["swept_automatically"]) == {"spillover", "peeking", "carryover"}
    assert "allowed_settings" not in payload
    assert "settings" not in payload
    prompt = " ".join(messages[0]["content"].split())
    assert "FIXED" in prompt
    assert "absence of a mention is NOT absence of a risk" in prompt
    assert "Never give \"the user didn't mention it\" as the reason" in prompt
    assert "failures_left_out" in prompt


def test_infeasible_designs_are_removed():
    payload = {**MODEL_PLAN, "designs": ["user_level", "switchback", "geo", "cuped"]}
    # Location targeting: user_level and cuped (a user-level split) are impossible;
    # geo is real.
    result = parse_plan(payload, {**FACTS, "target_level": "location", "n_groups": 6})
    assert result.designs == ["switchback", "geo"]
    assert result.preferred_design is None
    assert any("Removed user_level" in note for note in result.notes)
    assert (
        "Removed cuped: the change can't be assigned per user in this setup."
        in result.notes
    )

    # Switchback needs >= 2 groups; user_level and geo stay feasible. CUPED
    # needs pre-period data on the same users (FACTS does not mention it).
    single = parse_plan(payload, {**FACTS, "n_groups": 1, "interference": ["none"]})
    assert single.designs == ["user_level", "geo"]
    assert any("Removed switchback" in note for note in single.notes)
    assert (
        "Removed cuped: no pre-period data on the same users was mentioned."
        in single.notes
    )
    # With pre-period data stated, CUPED stays feasible.
    with_data = parse_plan(
        payload,
        {**FACTS, "n_groups": 1, "interference": ["none"], "pre_period_data": True},
    )
    assert with_data.designs == ["user_level", "geo", "cuped"]


def test_none_always_added_and_nothing_else_forced():
    # The planner decides which risks apply: spillover is not forced in even
    # when interference is shared supply.
    payload = {**MODEL_PLAN, "failures": ["carryover"]}
    result = parse_plan(payload, FACTS)
    assert result.failures == ["none", "carryover"]
    assert any("Added none" in note for note in result.notes)
    assert "spillover" not in result.failures

    unknown = parse_plan(payload, {**FACTS, "interference": ["unknown"]})
    assert "spillover" not in unknown.failures

    # A spillover the model chose is kept, even with interference none.
    chosen_spillover = {**MODEL_PLAN, "failures": ["none", "spillover"]}
    none = parse_plan(chosen_spillover, {**FACTS, "interference": ["none"]})
    assert none.failures == ["none", "spillover"]


def test_unknown_names_reject_plan_and_fall_back():
    bad_design = _FakeNexus(payload={**MODEL_PLAN, "designs": ["magic"]})
    result = plan(FACTS, nexus=bad_design)
    assert result.source == "fallback"
    assert "unknown design" in result.fallback_reason
    assert result.designs == plan_designs(FACTS).designs

    bad_failure = _FakeNexus(payload={**MODEL_PLAN, "failures": ["none", "novelty"]})
    result = plan(FACTS, nexus=bad_failure)
    assert result.source == "fallback"
    assert "unknown failure" in result.fallback_reason
    assert result.failures == list(GRID_FAILURES)


def test_model_error_falls_back():
    fake = _FakeNexus(error=RuntimeError("boom"))
    result = plan(FACTS, nexus=fake)
    assert result.source == "fallback"
    assert result.fallback_reason == "RuntimeError: boom"
    assert result.designs == plan_designs(FACTS).designs
    assert result.failures == list(GRID_FAILURES)
    assert result.sweeps == ["spillover", "peeking", "carryover"]
    assert result.preferred_design == "user_level"

    no_model = plan(FACTS, nexus=None)
    assert no_model.source == "fallback"
    assert no_model.fallback_reason == "no model available"


def test_model_settings_and_sweeps_are_ignored():
    payload = {
        **MODEL_PLAN,
        "settings": {"block_days": 7, "spillover_leak": 0.05},
        "sweeps": ["spillover"],
    }
    result = parse_plan(payload, FACTS)
    assert not hasattr(result, "settings")
    assert result.sweeps == ["spillover", "carryover"]  # all included, fixed range
    joined = " ".join(result.notes)
    assert "Ignored planner settings" in joined
    assert "Ignored planner sweeps" in joined


def test_preferred_design_is_set_by_code_not_model():
    payload = {**MODEL_PLAN, "preferred_design": "switchback"}
    result = parse_plan(payload, FACTS)
    assert result.preferred_design == "user_level"
    location = parse_plan(
        {**MODEL_PLAN, "designs": ["switchback"], "preferred_design": "switchback"},
        {**FACTS, "target_level": "location"},
    )
    assert location.preferred_design is None


def test_sweeps_are_every_included_sweepable_failure():
    payload = {**MODEL_PLAN, "failures": ["none", "spillover", "peeking", "carryover"]}
    result = parse_plan(payload, FACTS)
    assert result.sweeps == ["spillover", "peeking", "carryover"]
    none_only = parse_plan({**MODEL_PLAN, "failures": ["none"]}, FACTS)
    assert none_only.sweeps == []


def test_plan_module_imports_without_streamlit():
    code = (
        "import sys; import experiment_flight_sim.plan; "
        "assert 'streamlit' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_plan_accepts_srm_as_a_failure_mode():
    payload = {**MODEL_PLAN, "failures": ["none", "srm"]}
    result = parse_plan(payload, FACTS)
    assert result.failures == ["none", "srm"]
    assert result.sweeps == []  # srm has no intensity sweep
    assert result.source == "model"
    prompt = " ".join(build_messages(FACTS)[0]["content"].split())
    assert "sample ratio mismatch" in prompt
    assert "app versions, eligibility rules, bugs" in prompt


def test_switchback_dropped_for_shared_accounts_and_social_ties():
    payload = {**MODEL_PLAN, "designs": ["user_level", "switchback", "geo"]}
    # B2B SaaS bug: teammates share an account, so taking turns by company is
    # not a real design and the model's choice must be removed.
    account = parse_plan(
        payload,
        {**FACTS, "interference": ["shared_account"], "n_groups": 20, "group_label": "company"},
    )
    assert account.designs == ["user_level", "geo"]
    assert any("Removed switchback" in note for note in account.notes)
    ties = parse_plan(
        payload, {**FACTS, "interference": ["social_ties"], "n_groups": 20}
    )
    assert ties.designs == ["user_level", "geo"]
    assert any("Removed switchback" in note for note in ties.notes)


def test_switchback_dropped_above_group_cap():
    payload = {**MODEL_PLAN, "designs": ["user_level", "switchback", "geo"]}
    capped = parse_plan(payload, {**FACTS, "n_groups": 60})
    assert capped.designs == ["user_level", "geo"]
    assert any("Removed switchback" in note for note in capped.notes)
    # 20 groups with shared supply is the sensible switchback case: kept.
    kept = parse_plan(payload, {**FACTS, "n_groups": 20, "interference": ["shared_supply"]})
    assert kept.designs == ["user_level", "switchback", "geo"]
    assert not any("Removed switchback" in note for note in kept.notes)
    # The cap itself is allowed; one more group is not.
    assert "switchback" in parse_plan(payload, {**FACTS, "n_groups": 50}).designs
    assert "switchback" not in parse_plan(payload, {**FACTS, "n_groups": 51}).designs


def test_plan_retries_once_when_cut_off_by_token_cap():
    """A reasoning model can spend the whole budget on hidden reasoning and
    return no JSON (seen live on S5 at 4,096 completion tokens)."""
    budgets = []

    class _CutoffNexus:
        def complete(self, messages, *, log=None, step="agent", **kwargs):
            budgets.append(kwargs.get("max_tokens"))
            if len(budgets) == 1:
                return SimpleNamespace(
                    text="", finish_reason="length", completion_tokens=kwargs.get("max_tokens")
                )
            return SimpleNamespace(
                text=json.dumps(MODEL_PLAN), finish_reason="stop", completion_tokens=500
            )

    result = plan(FACTS, nexus=_CutoffNexus())
    assert result.source == "model"
    assert result.designs == ["user_level", "switchback"]
    assert budgets == [8192, 16384]


def test_plain_reason_rewrites_internal_leaks():
    # Exact leak seen live on S1: the CUPED gate read like a system error.
    assert _plain_reason(
        "cuped is not simulated because it is unavailable and facts.pre_period_data is null."
    ) == "CUPED was left out because no past data on the same users was mentioned."
    for leak in ("facts.", "null", "unavailable", "pre_period_data"):
        assert leak not in _plain_reason(
            "cuped is not simulated because it is unavailable and facts.pre_period_data is null."
        )

    # facts. prefix stripped and field names translated.
    assert _plain_reason(
        "facts.target_level is location and facts.n_groups is 6."
    ) == "the level the change can be assigned at is location and number of groups is 6."
    assert _plain_reason("facts.baseline was used.") == "baseline was used."
    assert (
        _plain_reason("geo is marked unavailable.")
        == "geo can't be used here."
    )
    assert (
        _plain_reason("facts.pre_period_data is false.")
        == "no past data on the same users was mentioned."
    )
    assert (
        _plain_reason("pre_period_data is not true.")
        == "no past data on the same users was mentioned."
    )
    assert (
        _plain_reason("pre_period_data is true.")
        == "past data on the same users was mentioned."
    )
    assert (
        _plain_reason("user_level is the main design.")
        == "user-level split is the main design."
    )
    # Standalone words only: no mangling inside other identifiers.
    assert _plain_reason("supercuped_x stays.") == "supercuped_x stays."


def test_plain_reason_never_crashes_or_empties():
    assert _plain_reason("") == ""
    assert _plain_reason("   ") == ""
    assert _plain_reason(None) == ""
    assert _plain_reason(123) == ""
    # Plain text passes through untouched.
    assert (
        _plain_reason("Couriers are shared within a city.")
        == "Couriers are shared within a city."
    )
    # Idempotent on already-clean text.
    once = _plain_reason("cuped is unavailable and facts.pre_period_data is null.")
    assert _plain_reason(once) == once


def test_parse_plan_cleans_model_rationale_and_notes():
    payload = {
        **MODEL_PLAN,
        "rationale": {
            "designs": (
                "user_level works; cuped is not simulated because it is unavailable "
                "and facts.pre_period_data is null."
            ),
            "failures_included": {
                "spillover": "facts.interference_note says couriers are shared."
            },
            "failures_left_out": {
                "peeking": "facts.target_level is user and facts.n_groups is 20."
            },
        },
        "notes": ["cuped is unavailable and facts.pre_period_data is null."],
    }
    result = parse_plan(payload, FACTS)
    designs_reason = result.rationale["designs"]
    assert "facts." not in designs_reason
    assert "null" not in designs_reason
    assert "pre_period_data" not in designs_reason
    assert "unavailable" not in designs_reason
    assert designs_reason.startswith("user-level split works; CUPED was left out because")
    assert result.rationale["failures_included"]["spillover"] == (
        "interference_note says couriers are shared."
    )
    assert result.rationale["failures_left_out"]["peeking"] == (
        "the level the change can be assigned at is user and number of groups is 20."
    )
    assert result.notes[0] == (
        "CUPED can't be used here and no past data on the same users was mentioned."
    )


def test_prompt_asks_for_plain_words_in_rationale_and_notes():
    prompt = " ".join(build_messages(FACTS)[0]["content"].split())
    assert "Write \"rationale\" and \"notes\" in plain words for a non-statistician" in prompt
    assert "Never mention payload field names" in prompt
    assert "pre_period_data" in prompt and "target_level" in prompt and "n_groups" in prompt
    assert "split people" in prompt
    assert "take turns by group (switchback)" in prompt
    assert "split whole groups (geo)" in prompt
    assert "CUPED (using past behavior)" in prompt
    assert "no past data on the same users was mentioned" in prompt


def test_clip_cuts_at_a_word_boundary_with_an_ellipsis():
    text = ("word " * 200).strip()
    out = _clip(text, 50)
    assert len(out) <= 50
    assert out.endswith("…")
    assert not out[:-1].endswith(" ")
    # every kept token is a whole word
    assert all(tok == "word" for tok in out[:-1].split())
    assert _clip("short text", 50) == "short text"
    assert _clip("  padded  ", 50) == "padded"


def test_long_design_rationale_is_not_cut_mid_word():
    long = (
        "The fee change can in principle be shown to individual customers, so a "
        "straight 50/50 split of people is possible, but customers in the same "
        "city share the same couriers, so that split will leak the effect between "
        "the two halves. With 20 whole cities available, we can also simulate "
        "taking turns by city over time (switchback) and splitting whole cities "
        "into treatment and control (geo), which are the realistic candidates "
        "for a pricing change that affects a shared courier pool."
    )
    payload = {
        "designs": ["user_level", "switchback"],
        "failures": ["none", "spillover"],
        "rationale": {"designs": long},
        "notes": [],
    }
    result = parse_plan(payload, FACTS)
    designs_text = result.rationale["designs"]
    assert designs_text == long or designs_text.endswith("…")
    assert "which are t" not in designs_text or "which are the" in designs_text
