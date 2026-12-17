"""UI tests for app.py using Streamlit's AppTest (offline, fake Nexus)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from experiment_flight_sim import GRID_FAILURES
from experiment_flight_sim.nexus import NexusClient

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture(autouse=True)
def _few_simulation_runs(monkeypatch):
    """Keep UI tests fast: the app uses the real engine, so lower runs per cell."""
    # 10 runs/cell keeps the full results grid well under the AppTest timeout
    # even on a loaded CI machine; the tests assert structure, not numbers.
    monkeypatch.setenv("EFS_APP_RUNS", "10")

FULL_FIELDS = {
    "business_type": "e-commerce",
    "change": "new checkout button",
    "metric": "purchase rate",
    "metric_unit": "% of sessions",
    "metric_type": "binary",
    "baseline": 0.10,
    "baseline_period": "month",
    "minimum_effect_pct": 3,
    "interference": ["shared_supply"],
    "target_level": "user",
    "n_users": 50_000,
    "n_groups": 20,
    "group_label": "region",
    "duration_days": 21,
}

FULL_TURN = {
    "fields": FULL_FIELDS,
    "declined": [],
    "conflicts": [],
    "reply": "I have everything I need — confirm the setup below.",
    "ready": True,
}

RECOMMENDATION = {
    "recommended_design": "switchback",
    "recommendation": "Run a switchback for 28 days.",
    "remaining_risks": [],
}

PLAN = {
    "designs": ["user_level", "switchback"],
    "failures": ["none", "spillover", "carryover"],
    "rationale": {
        "designs": "Shared supply makes spillover likely.",
        "failures_included": {
            "spillover": "Couriers are shared within a city.",
            "carryover": "A fee change can keep affecting ordering habits.",
        },
        "failures_left_out": {"peeking": "Results are read only at the end."},
    },
    "notes": ["Carryover is approximated."],
}


class _FakeNexus:
    """Stands in for NexusClient; dispatches on the agent step."""

    def __init__(
        self,
        parse_turns: list[dict] | None = None,
        parse_error: Exception | None = None,
    ) -> None:
        self.parse_turns = list(parse_turns or [FULL_TURN])
        self.parse_error = parse_error
        self.plan_text = json.dumps(PLAN)
        self.recommend_text = json.dumps(RECOMMENDATION)
        self.calls: list[tuple[str, list]] = []

    def complete(
        self, messages, *, log=None, step="agent", response_format=None, **kwargs
    ):
        self.calls.append((step, messages))
        if step == "Parse":
            if self.parse_error is not None:
                raise self.parse_error
            turn = self.parse_turns.pop(0) if len(self.parse_turns) > 1 else self.parse_turns[0]
            return SimpleNamespace(text=json.dumps(turn))
        if step == "Plan":
            return SimpleNamespace(text=self.plan_text)
        return SimpleNamespace(text=self.recommend_text)


def _use_fake_nexus(monkeypatch, fake: _FakeNexus) -> _FakeNexus:
    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: fake)
    return fake


@pytest.fixture
def fake_nexus(monkeypatch):
    return _use_fake_nexus(monkeypatch, _FakeNexus())


def _run_intake_to_results(at: AppTest) -> AppTest:
    """Drive the chat through extraction and submit the confirm card."""
    at.chat_input[0].set_value("Test a new checkout button on purchase rate.").run()
    assert at.session_state["intake"].complete()
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()
    return at


def test_intake_stage_is_chat_only(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()

    assert not at.exception
    assert len(at.chat_input) == 1
    assert [s.value for s in at.subheader] == ["Experiment intake"]
    # No form inputs anywhere until the confirm card appears.
    assert len(at.number_input) == 0
    assert len(at.selectbox) == 0
    assert len(at.multiselect) == 0


def test_missing_key_shows_error_and_no_chat(monkeypatch):
    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: None)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()

    assert not at.exception
    assert len(at.chat_input) == 0
    assert any("FIREWORKS_API_KEY" in e.value for e in at.error)


def test_confirm_moves_to_results_with_read_only_transcript(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    assert not at.exception
    assert at.session_state["stage"] == "results"
    assert len(at.chat_input) == 0  # transcript is read-only
    labels = [b.label for b in at.button]
    assert "Edit setup" in labels and "New experiment" in labels
    assert len(at.metric) == 4
    subheaders = [s.value for s in at.subheader]
    # Main column order: Recommendation -> matrix -> See the math -> routing log.
    assert subheaders == [
        "Experiment intake",
        "Recommendation",
        "How each design holds up",
        "Routing log",
    ]
    assert len(at.success) == 1
    # Rationale and sweep tables live inside the collapsed "See the math" expander.
    math = [e for e in at.expander if e.label == "See the math"][0]
    assert math.proto.expanded is False
    assert any("Why these simulations" in m.value for m in math.markdown)
    assert any("Failure intensity sweeps" in m.value for m in math.markdown)
    assert len(math.dataframe) >= 1
    # Sweep headings use plain labels, never raw spec keys.
    math_markdown = "\n".join(m.value for m in math.markdown)
    assert (
        "**Customers affect each other** — share of the lift leaking: "
        "5%, 10%, 20%, 30%, 50%" in math_markdown
    )
    assert (
        "**Effect lingers** — share of the effect lingering: 25%, 50%, 75%"
        in math_markdown
    )
    assert any("Carryover is approximated" in i.value for i in math.info)
    # Design x failure matrix: plain labels and colour classes in the HTML.
    matrix_html = "\n".join(m.value for m in at.markdown)
    assert 'class="matrix-cell' in matrix_html
    assert "Split customers 50/50" in matrix_html
    assert "Alternate regions over time" in matrix_html
    assert "No problems" in matrix_html
    assert "Customers affect each other" in matrix_html
    assert any(
        f"matrix-cell {status}" in matrix_html for status in ("red", "amber", "green")
    )
    # srm is not in this plan: no SRM bar, and the guardrail note is shown instead.
    assert "Affects every design" not in matrix_html
    rendered = matrix_html + math_markdown + "\n".join(c.value for c in at.caption)
    assert "spillover_leak" not in rendered
    assert "peek_daily" not in rendered
    assert "`carryover`" not in rendered
    # The Plan step chose the designs, failures and sweeps (validated by code).
    plan_result = at.session_state["plan"]
    assert plan_result.source == "model"
    assert plan_result.designs == ["user_level", "switchback"]
    assert plan_result.failures == ["none", "spillover", "carryover"]
    assert "srm" not in plan_result.failures
    assert plan_result.sweeps == ["spillover", "carryover"]
    assert plan_result.preferred_design == "user_level"
    assert plan_result.rationale["designs"].startswith("Shared supply")
    assert any("sample ratio mismatch" in i.value.lower() for i in at.info)
    # Intake metadata flows into the simulation spec and the Recommend call.
    assert at.session_state["spec"]["metric_type"] == "binary"
    assert at.session_state["spec"]["baseline"] == pytest.approx(
        1 - 0.9 ** (1 / 30)  # 10% per month converted to a daily rate
    )
    assert at.session_state["intake_context"]["business_type"] == "e-commerce"
    assert at.session_state["intake_context"]["baseline_period"] == "month"
    assert any("7.1%" in c.value for c in at.caption)
    steps = [step for step, _ in fake_nexus.calls]
    assert "Parse" in steps and "Plan" in steps and "Recommend" in steps
    recommend_messages = [m for s, m in fake_nexus.calls if s == "Recommend"][0]
    assert "experiment_context" in recommend_messages[1]["content"]
    assert "sweep_summary" in recommend_messages[1]["content"]


def test_fallback_plan_shows_reason_caption(monkeypatch):
    fake = _FakeNexus()
    fake.plan_text = "not json"
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    assert not at.exception
    plan_result = at.session_state["plan"]
    assert plan_result.source == "fallback"
    assert "ValueError" in plan_result.fallback_reason
    assert plan_result.designs == ["user_level", "switchback"]  # plan_designs rules
    assert plan_result.failures == list(GRID_FAILURES)
    captions = [c.value for c in at.caption]
    assert any("Deterministic fallback plan" in c for c in captions)


def test_block_sweep_skipped_without_switchback(monkeypatch):
    fake = _FakeNexus()
    fake.plan_text = json.dumps({
        **PLAN,
        "designs": ["user_level"],
        "failures": ["none"],
    })
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.chat_input[0].set_value("Test a new checkout button on purchase rate.").run()
    # interference is shared_supply in FULL_FIELDS, so use a plain user-level
    # turn by editing the plan path: the model plan with only user_level is
    # still feasible for user targeting.
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()

    assert not at.exception
    assert at.session_state["plan"].designs == ["user_level"]
    assert at.session_state["plan"].failures == ["none"]
    # Rationale exists, so "See the math" appears even with no sweep tables.
    math = [e for e in at.expander if e.label == "See the math"]
    assert math
    assert not any("Failure intensity sweeps" in m.value for m in math[0].markdown)
    assert not any("Switchback block length" in m.value for m in math[0].markdown)


def test_fallback_recommendation_shows_reason_caption(monkeypatch):
    fake = _FakeNexus()
    fake.recommend_text = "not json"
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    assert not at.exception
    captions = [c.value for c in at.caption]
    assert any("Deterministic fallback" in c for c in captions)
    assert any("ValueError" in c for c in captions)


def test_conflict_is_shown_and_does_not_overwrite_field(monkeypatch):
    turns = [
        {
            "fields": {"business_type": "retail", "change": "promo", "metric": "sales revenue"},
            "declined": [],
            "conflicts": [],
            "reply": "What is the baseline value today?",
            "ready": False,
        },
        {
            "fields": {"baseline": 0.8, "metric": "orders"},
            "declined": [],
            "conflicts": [{
                "field": "metric",
                "previous": "sales revenue",
                "new": "orders",
                "question": "Should the metric be sales revenue or orders?",
            }],
            "reply": "Should the metric be sales revenue or orders?",
            "ready": False,
        },
    ]
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=turns))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()

    at.chat_input[0].set_value("Orders.").run()
    at.chat_input[0].set_value("0.8 orders per user per week.").run()

    assert not at.exception
    assert at.session_state["intake"].extracted["metric"] == "sales revenue"
    assert at.session_state["intake"].extracted["baseline"] == 0.8
    assert at.session_state["intake"].conflicts[0]["field"] == "metric"
    assert any("sales revenue" in w.value for w in at.warning)
    assert at.session_state["chat"][-1]["content"].startswith("Should the metric")


def test_unresolved_conflict_hides_confirm_card(monkeypatch):
    turns = [
        FULL_TURN,
        {
            "fields": {"metric": "orders"},
            "declined": [],
            "conflicts": [{
                "field": "metric",
                "previous": "purchase rate",
                "new": "orders",
                "question": "Which metric should I use?",
            }],
            "reply": "Which metric should I use?",
            "ready": True,
        },
    ]
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=turns))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.chat_input[0].set_value("Here are all the details.").run()
    at.chat_input[0].set_value("Actually the metric is orders.").run()

    assert not at.exception
    assert at.session_state["intake"].complete()  # all fields still resolved
    assert at.session_state["intake"].conflicts
    assert any("purchase rate" in w.value for w in at.warning)
    assert not any(b.label == "Run simulation" for b in at.button)


def test_ready_with_missing_field_keeps_asking(monkeypatch):
    # The model claims completion but forgot to store n_users.
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[{
        "fields": {k: v for k, v in FULL_FIELDS.items() if k != "n_users"},
        "declined": [],
        "conflicts": [],
        "reply": "That covers everything required.",
        "ready": True,
    }]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.chat_input[0].set_value("Individual users, 15,000 of them.").run()

    assert not at.exception
    reply = at.session_state["chat"][-1]["content"]
    assert "One more thing" in reply
    assert "how many customers or users" in reply
    assert at.session_state["intake"].pending() == ["n_users"]
    assert not any(b.label == "Run simulation" for b in at.button)


def test_edit_setup_returns_to_intake_with_chat_intact(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)
    chat_before = list(at.session_state["chat"])

    edit = [b for b in at.button if b.label == "Edit setup"][0]
    edit.click().run()

    assert not at.exception
    assert at.session_state["stage"] == "intake"
    assert len(at.chat_input) == 1
    assert at.session_state["chat"] == chat_before
    assert any(b.label == "Run simulation" for b in at.button)


def test_new_experiment_resets_chat_and_results(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    new = [b for b in at.button if b.label == "New experiment"][0]
    new.click().run()

    assert not at.exception
    assert at.session_state["stage"] == "intake"
    assert len(at.chat_input) == 1
    assert len(at.session_state["chat"]) == 1
    assert at.session_state["intake"].extracted == {}
    assert "spec" not in at.session_state
    assert "recommendation" not in at.session_state
    assert "intake_context" not in at.session_state


def test_model_error_shows_reply_without_crashing(monkeypatch):
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_error=RuntimeError("nexus down")))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.chat_input[0].set_value("Test a new checkout button.").run()

    assert not at.exception
    reply = at.session_state["chat"][-1]["content"]
    assert "The model call failed" in reply
    assert "nexus down" in reply
    assert len(at.chat_input) == 1  # stays on intake


def test_everyone_with_one_group_shows_no_runnable_design(monkeypatch):
    fields = {
        **FULL_FIELDS,
        "interference": ["none"],
        "target_level": "everyone",
        "n_groups": 1,
    }
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[{
        "fields": fields,
        "declined": [],
        "conflicts": [],
        "reply": "Got it.",
        "ready": True,
    }]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.chat_input[0].set_value("Global-only rollout.").run()
    assert at.session_state["intake"].complete()
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()

    assert not at.exception
    assert at.session_state["plan"].designs == []
    subheaders = [s.value for s in at.subheader]
    assert "No runnable design" in subheaders
    assert "Crash-test heatmap" not in subheaders
    assert any("Global-only rollouts" in w.value for w in at.warning)


def test_plan_with_srm_hides_the_srm_guardrail_note(monkeypatch):
    fake = _FakeNexus()
    fake.plan_text = json.dumps({
        **PLAN,
        "designs": ["user_level"],
        "failures": ["none", "srm"],
    })
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    assert not at.exception
    assert at.session_state["plan"].failures == ["none", "srm"]
    assert not any("sample ratio mismatch" in i.value.lower() for i in at.info)
    matrix_html = "\n".join(m.value for m in at.markdown)
    # srm is not a matrix column; it is one red full-width bar under the matrix.
    assert "Some users never get the change" not in matrix_html
    assert 'class="srm-bar srm-bar-red"' in matrix_html
    assert "Affects every design" in matrix_html
    assert "too high here" in matrix_html


def test_nan_results_render_couldnt_simulate(monkeypatch):
    import pandas as pd

    import experiment_flight_sim.app_ui as app_ui

    def _nan_run(spec, designs, failures, n_runs, seed):
        rows = [
            {
                "design": design,
                "failure": failure,
                "n_runs": n_runs,
                "true_effect": 0.03,
                "mean_estimate": float("nan"),
                "bias_pct": float("nan"),
                "false_positive_rate": float("nan"),
                "power": float("nan"),
                "ci_coverage": float("nan"),
                "runtime_s": 0.0,
                "note": "could not simulate",
            }
            for design in designs
            for failure in failures
        ]
        return pd.DataFrame(rows)

    monkeypatch.setattr(app_ui, "_run", _nan_run)
    _use_fake_nexus(monkeypatch, _FakeNexus())
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    assert not at.exception
    matrix_html = "\n".join(m.value for m in at.markdown)
    assert "Couldn't simulate" in matrix_html
    assert "matrix-cell grey" in matrix_html


def test_break_text_noisy_point_matches_matrix_wording():
    from experiment_flight_sim.app_ui import _break_text

    assert (
        _break_text("spillover", {"threshold": None, "reasons": [], "noisy_at": 0.1})
        == "does not break consistently (one noisy point at 10%)"
    )
    assert (
        _break_text("spillover", {"threshold": None, "reasons": [], "noisy_at": None})
        == "does not break across the swept range"
    )
    assert (
        _break_text(
            "spillover", {"threshold": 0.2, "reasons": ["bias"], "noisy_at": None}
        )
        == "breaks at 20% (bias)"
    )


def test_peeking_sweep_heading_uses_plain_words(monkeypatch):
    fake = _FakeNexus()
    fake.plan_text = json.dumps({
        **PLAN,
        "designs": ["user_level"],
        "failures": ["none", "peeking"],
    })
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)

    assert not at.exception
    math = [e for e in at.expander if e.label == "See the math"][0]
    math_markdown = "\n".join(m.value for m in math.markdown)
    assert (
        "**Checking results early** — number of looks over the test: 2, 4, 7, 14, 28"
        in math_markdown
    )
    assert "peek_daily" not in math_markdown
