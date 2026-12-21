"""Tests for the pre-computed demo examples (loader + landing-page buttons)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from experiment_flight_sim import demo_examples
from experiment_flight_sim.intake import IntakeSession, to_simulation_spec
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.plan import Plan
from experiment_flight_sim.recommend import Recommendation, ReviewResult

APP = str(Path(__file__).resolve().parents[1] / "app.py")

CONFIRMED = {
    "business_type": "food delivery",
    "change": "lower the delivery fee",
    "metric": "orders",
    "metric_unit": "orders per user per week",
    "metric_type": "count",
    "baseline": 0.8,
    "baseline_period": "week",
    "minimum_effect_pct": 3.0,
    "interference": ["shared_supply"],
    "interference_note": "couriers are shared within a city",
    "pre_period_data": None,
    "target_level": "user",
    "n_users": 50000,
    "n_users_basis": "total",
    "n_groups": 20,
    "group_size": 2500,
    "group_label": "city",
    "duration_days": 28,
}


def _grid_row(design, failure, bias, power, coverage=0.95, fpr=0.05):
    return {
        "design": design,
        "failure": failure,
        "n_runs": 200,
        "true_effect": 0.03,
        "mean_estimate": 0.03 * (1 + bias / 100),
        "bias_pct": bias,
        "false_positive_rate": fpr,
        "power": power,
        "ci_coverage": coverage,
        "sd_estimate": 0.01,
        "runtime_s": 0.1,
        "note": "",
    }


def _snapshot() -> dict:
    results = [
        _grid_row("user_level", "none", 0.0, 0.95),
        _grid_row("user_level", "spillover", -27.0, 0.5, 0.7),
        _grid_row("user_level", "carryover", 0.0, 0.95),
        _grid_row("switchback", "none", 0.0, 1.0),
        _grid_row("switchback", "spillover", 0.0, 1.0),
        _grid_row("switchback", "carryover", -30.0, 0.4, 0.6),
    ]
    sweeps = []
    for i, intensity in enumerate([0.05, 0.1, 0.2, 0.3, 0.5]):
        sweeps.append(
            {
                "design": "user_level",
                "failure": "spillover",
                "param": "spillover_leak",
                "intensity": intensity,
                "bias_pct": -90.0 * intensity,
                "false_positive_rate": 0.05,
                "power": 0.8 - i * 0.1,
                "ci_coverage": 0.95 - i * 0.05,
                "breaks": intensity >= 0.1,
                "reasons": ["bias"] if intensity >= 0.1 else [],
                "sd_estimate": 0.01,
                "true_effect": 0.03,
                "n_runs": 200,
                "note": "",
            }
        )
        sweeps.append(
            {
                "design": "switchback",
                "failure": "spillover",
                "param": "spillover_leak",
                "intensity": intensity,
                "bias_pct": 0.0,
                "false_positive_rate": 0.05,
                "power": 1.0,
                "ci_coverage": 0.95,
                "breaks": False,
                "reasons": [],
                "sd_estimate": 0.01,
                "true_effect": 0.03,
                "n_runs": 200,
                "note": "",
            }
        )
    for intensity in [0.25, 0.5, 0.75]:
        sweeps.append(
            {
                "design": "switchback",
                "failure": "carryover",
                "param": "carryover",
                "intensity": intensity,
                "bias_pct": -60.0 * intensity,
                "false_positive_rate": 0.05,
                "power": 0.4,
                "ci_coverage": 0.6,
                "breaks": True,
                "reasons": ["bias"],
                "sd_estimate": 0.01,
                "true_effect": 0.03,
                "n_runs": 200,
                "note": "",
            }
        )
    block_sweep = [
        {
            "block_days": days,
            "bias_pct": bias,
            "power": 0.9,
            "ci_coverage": 0.9,
            "false_positive_rate": 0.05,
            "sd_estimate": 0.01,
            "true_effect": 0.03,
            "n_runs": 200,
            "note": "",
        }
        for days, bias in [(1, -30.0), (2, -20.0), (3, -10.0), (7, 0.0)]
    ]
    return {
        "meta": {
            "id": "delivery_fee",
            "scenario": "S1",
            "question": "We run food delivery in 20 cities…",
            "label": "Delivery fee · 20 cities",
            "blurb": "Shared drivers → take turns by city (switchback)",
            "generated_at": "2026-12-20T23:00:00+00:00",
            "n_runs": 200,
            "seed": 42,
        },
        "chat": [
            {"role": "assistant", "content": "Hi!"},
            {"role": "user", "content": "We run food delivery in 20 cities…"},
            {"role": "assistant", "content": "Confirmed — running the simulation."},
        ],
        "intake": {
            "extracted": dict(CONFIRMED),
            "declined": [],
            "conflicts": [],
            "risk_ratings": {"spillover": {"level": "high", "why": "shared couriers"}},
        },
        "confirmed": CONFIRMED,
        "spec": to_simulation_spec(CONFIRMED),
        "plan": {
            "designs": ["user_level", "switchback"],
            "failures": ["none", "spillover", "carryover"],
            "preferred_design": "user_level",
            "sweeps": ["spillover", "carryover"],
            "rationale": {"designs": "Shared supply makes spillover likely."},
            "notes": [],
            "source": "model",
            "fallback_reason": None,
        },
        "results": results,
        "sweeps": sweeps,
        "block_sweep": block_sweep,
        "best_block": 7,
        "block_note": None,
        "recommendation": {
            "design": "switchback",
            "title": "Take turns by city, switching every 7 days",
            "why": "Splitting people 50/50 would show only about 70% of the real effect.",
            "do": ["fix the end date", "ignore the first day after each switch"],
            "check": "the split of city-days is close to 50/50",
            "remaining_risks": [],
            "source": "model",
            "fallback_reason": None,
            "too_small": False,
        },
        "review": {
            "verdict": "pass",
            "issues": [],
            "recommendation": None,
            "source": "passed",
            "reason": None,
            "disagreement": None,
        },
        "redteam": None,
        "logs": {
            "intake": [{"step": "Parse", "model": "m", "seconds": 1.0, "status": "ok"}],
            "plan": [{"step": "Plan", "model": "m", "seconds": 2.0, "status": "ok"}],
            "run": [
                {"step": "Simulate", "model": "local Python", "seconds": 30.0, "status": "ok"},
                {"step": "Sweep", "model": "local Python", "seconds": 20.0, "status": "ok"},
                {"step": "Block sweep", "model": "local Python", "seconds": 5.0, "status": "ok"},
            ],
            "recommend": [{"step": "Recommend", "model": "m", "seconds": 3.0, "status": "ok"}],
            "redteam": [],
        },
    }


def _write_examples(tmp_path: Path) -> None:
    for example in demo_examples.EXAMPLES:
        payload = _snapshot()
        payload["meta"]["id"] = example["id"]
        (tmp_path / example["file"]).write_text(json.dumps(payload), encoding="utf-8")


def test_available_examples_skips_missing_files(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_examples, "EXAMPLES_DIR", tmp_path)
    assert demo_examples.available_examples() == []
    _write_examples(tmp_path)
    found = demo_examples.available_examples()
    assert [item["id"] for item in found] == [e["id"] for e in demo_examples.EXAMPLES]


def test_load_example_rebuilds_state(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_examples, "EXAMPLES_DIR", tmp_path)
    _write_examples(tmp_path)
    data = demo_examples.load_example("delivery_fee")

    assert isinstance(data["intake"], IntakeSession)
    assert data["intake"].ready is True
    assert data["intake"].risk_rating("spillover")["level"] == "high"
    assert isinstance(data["plan"], Plan)
    assert data["plan"].designs == ["user_level", "switchback"]
    assert isinstance(data["recommendation"], Recommendation)
    assert data["recommendation"].design == "switchback"
    assert isinstance(data["review"], ReviewResult)
    assert data["review"].source == "passed"
    assert data["redteam_report"] is None
    assert data["best_block"] == 7
    assert len(data["results"]) == 6
    assert len(data["sweeps"]) > 0
    assert len(data["block_sweep"]) == 4
    assert [r.step for r in data["run_log"].records] == [
        "Simulate", "Sweep", "Block sweep"
    ]
    assert data["meta"]["generated_at"].startswith("2026-12-20")


@pytest.mark.parametrize("example_id", [item["id"] for item in demo_examples.EXAMPLES])
def test_committed_example_snapshots_load(example_id):
    """The snapshots committed in examples/ stay loadable and complete."""
    example = next(item for item in demo_examples.EXAMPLES if item["id"] == example_id)
    path = demo_examples.EXAMPLES_DIR / example["file"]
    if not path.is_file():
        pytest.skip(f"{path} not present")
    data = demo_examples.load_example(example_id)
    assert data["recommendation"] is not None
    assert data["recommendation"].source == "model"
    assert data["intake_context"]
    assert not data["results"].empty
    assert data["redteam_report"] is not None
    assert data["redteam_report"].status == "ok"


def test_landing_button_opens_example_without_model_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_examples, "EXAMPLES_DIR", tmp_path)
    _write_examples(tmp_path)
    calls: list[str] = []

    class _RecordingNexus:
        def complete(self, *args, **kwargs):  # pragma: no cover - must not run
            calls.append("called")
            return SimpleNamespace(text="{}")

    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: _RecordingNexus())

    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    example_buttons = [b for b in at.button if b.key == "example_delivery_fee"]
    assert example_buttons, [b.label for b in at.button]

    example_buttons[0].click().run()
    assert not at.exception
    assert calls == []
    text = "\n".join(m.value for m in at.markdown) + "\n".join(c.value for c in at.caption)
    assert "Pre-computed example" in text
    assert "Our recommendation" in [h.value for h in at.header]
    assert "Crash test" in [h.value for h in at.header]
    assert "Show the math" in [h.value for h in at.header]
    # The stored routing log is shown (real simulation seconds preserved).
    assert any("Simulate" in str(df.value) for df in at.dataframe)

    # New experiment returns to the landing page and clears the snapshot.
    new_button = [b for b in at.button if b.label == "New experiment"]
    assert new_button
    new_button[0].click().run()
    assert not at.exception
    assert at.session_state["stage"] == "landing"
    assert at.session_state.get("example") is None
