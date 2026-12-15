"""UI tests for app.py using Streamlit's AppTest (offline, fake Nexus)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from experiment_flight_sim.nexus import NexusClient

APP = str(Path(__file__).resolve().parents[1] / "app.py")

FULL_EXTRACTION = {
    "change": "new checkout button",
    "metric": "purchase rate",
    "baseline": 0.8,
    "minimum_effect_pct": 3,
    "traffic_users": 50_000,
    "duration_days": 28,
    "unit": "user",
    "known_risks": [],
}

RECOMMENDATION = {
    "recommended_design": "switchback",
    "recommendation": "Run a switchback for 28 days.",
    "remaining_risks": [],
}


class _FakeNexus:
    """Stands in for NexusClient; dispatches on the agent step."""

    def __init__(self, parse_error: Exception | None = None) -> None:
        self.parse_error = parse_error
        self.calls: list[str] = []

    def complete(
        self, messages, *, log=None, step="agent", response_format=None, **kwargs
    ):
        self.calls.append(step)
        if step == "Parse":
            if self.parse_error is not None:
                raise self.parse_error
            return SimpleNamespace(text=json.dumps(FULL_EXTRACTION))
        return SimpleNamespace(text=json.dumps(RECOMMENDATION))


def _use_fake_nexus(monkeypatch, fake: _FakeNexus) -> _FakeNexus:
    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: fake)
    return fake


@pytest.fixture
def fake_nexus(monkeypatch):
    return _use_fake_nexus(monkeypatch, _FakeNexus())


def _run_intake_to_results(at: AppTest) -> AppTest:
    """Drive the chat through extraction and submit the confirm card."""
    at.chat_input[0].set_value("Test a new checkout button on purchase rate.").run()
    assert at.session_state["intake"].can_confirm()
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()
    return at


def test_intake_stage_is_chat_only(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()

    assert not at.exception
    assert len(at.chat_input) == 1
    assert [s.value for s in at.subheader] == ["Experiment intake"]
    assert len(at.sidebar.number_input) == 0
    assert len(at.sidebar.selectbox) == 0
    assert len(at.sidebar.multiselect) == 0


def test_missing_key_shows_error_and_no_chat(monkeypatch):
    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: None)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()

    assert not at.exception
    assert len(at.chat_input) == 0
    assert any("FIREWORKS_API_KEY" in e.value for e in at.error)


def test_confirm_moves_to_results_with_read_only_transcript(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=30)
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
    assert "Results" in subheaders
    assert "Recommendation" in subheaders
    assert "Routing log" in subheaders
    assert len(at.success) == 1
    assert "Parse" in fake_nexus.calls and "Recommend" in fake_nexus.calls


def test_edit_setup_returns_to_intake_with_chat_intact(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    _run_intake_to_results(at)
    chat_before = list(at.session_state["chat"])

    edit = [b for b in at.button if b.label == "Edit setup"][0]
    edit.click().run()

    assert not at.exception
    assert at.session_state["stage"] == "intake"
    assert len(at.chat_input) == 1
    assert at.session_state["chat"] == chat_before
    assert at.session_state["has_results"] is False
    assert any(b.label == "Run simulation" for b in at.button)


def test_new_experiment_resets_chat_and_results(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=30)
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


def test_model_error_shows_reply_without_crashing(monkeypatch):
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_error=RuntimeError("nexus down")))
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    at.chat_input[0].set_value("Test a new checkout button.").run()

    assert not at.exception
    reply = at.session_state["chat"][-1]["content"]
    assert "The model call failed" in reply
    assert "nexus down" in reply
    assert len(at.chat_input) == 1  # stays on intake
