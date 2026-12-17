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
    "experiment_unit": "user",
    "n_units": 50_000,
    "n_clusters": 20,
    "units_per_cluster": 2_500,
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


class _FakeNexus:
    """Stands in for NexusClient; dispatches on the agent step."""

    def __init__(
        self,
        parse_turns: list[dict] | None = None,
        parse_error: Exception | None = None,
    ) -> None:
        self.parse_turns = list(parse_turns or [FULL_TURN])
        self.parse_error = parse_error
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
    assert "Crash-test heatmap" in subheaders
    assert "Robustness sweeps" in subheaders
    assert "Results" in subheaders
    assert "Recommendation" in subheaders
    assert "Routing log" in subheaders
    assert len(at.success) == 1
    # Every grid failure mode runs for every experiment (novelty is cut;
    # SRM is a guardrails note, not a grid column).
    assert at.session_state["failures"] == tuple(GRID_FAILURES)
    assert "srm" not in at.session_state["failures"]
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
    assert "Parse" in steps and "Recommend" in steps
    recommend_messages = [m for s, m in fake_nexus.calls if s == "Recommend"][0]
    assert "experiment_context" in recommend_messages[1]["content"]
    assert "sweep_summary" in recommend_messages[1]["content"]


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
    # The model claims completion but forgot to store experiment_unit.
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[{
        "fields": {k: v for k, v in FULL_FIELDS.items() if k != "experiment_unit"},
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
    assert "What gets randomized" in reply
    assert at.session_state["intake"].pending() == ["experiment_unit"]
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
