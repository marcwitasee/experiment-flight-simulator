"""UI tests for app.py using Streamlit's AppTest (offline, fake Nexus)."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from experiment_flight_sim import GRID_FAILURES
from experiment_flight_sim.nexus import NexusClient

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def _charts(block):
    """Altair charts under an AppTest block (st.altair_chart -> Vega-Lite)."""
    return list(block.get("arrow_vega_lite_chart")) + list(
        block.get("vega_lite_chart")
    )


def _chart_spec(chart) -> str:
    """The Vega-Lite JSON spec of a chart element."""
    return chart.proto.spec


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
    "title": "Take turns by region, switching every 7 days",
    "why": "Splitting people 50/50 would show only about 70% of the real effect, "
    "while taking turns keeps the answer close.",
    "do": [
        "fix the end date in advance and don't stop early",
        "alternate whole regions, switching every 7 days",
        "ignore the first day after each switch (washout)",
    ],
    "check": "the split of region-days is close to 50/50",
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
        self.review_text = json.dumps({"verdict": "pass", "issues": [], "revised": None})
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
        if step == "Review":
            return SimpleNamespace(text=self.review_text)
        return SimpleNamespace(text=self.recommend_text)


def _use_fake_nexus(monkeypatch, fake: _FakeNexus) -> _FakeNexus:
    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: fake)
    return fake


@pytest.fixture
def fake_nexus(monkeypatch):
    return _use_fake_nexus(monkeypatch, _FakeNexus())


def _fake_redteam_report():
    """A RedTeamReport with one valid and one rejected attack, no model calls."""
    from experiment_flight_sim.redteam import AttackIdea, AttackResult, RedTeamReport

    valid_idea = AttackIdea(
        slug="courier_backlog",
        title="Courier backlog",
        mechanism="Backlogs slow couriers, so treated orders fall.",
        intensity_key="backlog_days",
        default_intensity=0.3,
        brief="Scale down treated rate during the backlog.",
    )
    rejected_idea = AttackIdea(
        slug="regional_outage",
        title="Regional outage",
        mechanism="A region's logging pipeline goes dark.",
        intensity_key="outage",
        default_intensity=0.2,
        brief="Drop a region's rows.",
    )
    rows = [
        {
            "design": design,
            "n_runs": 100,
            "true_effect": 0.03,
            "mean_estimate": 0.021,
            "bias_pct": -30.0,
            "false_positive_rate": 0.05,
            "power": 0.4,
            "ci_coverage": 0.7,
            "sd_estimate": 0.02,
            "runtime_s": 1.0,
            "note": "",
        }
        for design in ("user_level", "switchback")
    ]
    baseline_rows = [
        {
            "design": design,
            "failure": "none",
            "n_runs": 100,
            "true_effect": 0.03,
            "bias_pct": 0.0,
            "false_positive_rate": 0.05,
            "power": 0.8,
            "ci_coverage": 0.95,
            "sd_estimate": 0.02,
            "note": "",
        }
        for design in ("user_level", "switchback")
    ]
    return RedTeamReport(
        status="ok",
        recommended_design="switchback",
        designs=["user_level", "switchback"],
        baseline_rows=baseline_rows,
        ideas=[valid_idea, rejected_idea],
        attacks=[
            AttackResult(valid_idea, "valid", attempts=1, checks={"runs": True}, rows=rows),
            AttackResult(
                rejected_idea,
                "rejected",
                attempts=3,
                error="moves_results: the attack does not change bias at its default intensity",
            ),
        ],
        n_runs=100,
    )


def _fake_redteam_log():
    from experiment_flight_sim import RoutingLog

    log = RoutingLog()
    usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
    log.record("Red team: propose", "strong-model", 3.0, usage=usage)
    log.record("Red team: write courier_backlog", "fast-a", 2.0, usage=usage)
    log.record("Red team: write regional_outage", "fast-b", 1.0, usage=usage)
    log.record("Red team: retry regional_outage", "fast-b", 1.2, usage=usage)
    return log


START_LABEL = "Start crash-testing your experiment"


def _start_intake(at: AppTest) -> AppTest:
    """Click the landing page's start button to open the chat."""
    start = [b for b in at.button if b.label == START_LABEL][0]
    start.click().run()
    return at


def _run_intake_to_results(at: AppTest) -> AppTest:
    """Drive the chat through extraction and submit the confirm card."""
    if at.session_state["stage"] == "landing":
        _start_intake(at)
    at.chat_input[0].set_value(
        "Test a new checkout button on purchase rate. Customers share limited stock."
    ).run()
    assert at.session_state["intake"].complete()
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()
    return at


def test_landing_page_shows_about_and_start_button(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()

    assert not at.exception
    # The home page is an about section plus one start button; no chat yet.
    assert at.session_state["stage"] == "landing"
    assert len(at.chat_input) == 0
    assert len(at.subheader) == 0
    html = "\n".join(m.value for m in at.markdown)
    assert "Test your experiment plan before you run it." in html
    assert "efs-hero" in html
    start = [b for b in at.button if b.label == START_LABEL]
    assert len(start) == 1
    # Clicking start opens the chat intake below the landing content, which
    # stays on screen.
    start[0].click().run()
    assert not at.exception
    assert at.session_state["stage"] == "intake"
    assert len(at.chat_input) == 1
    assert [s.value for s in at.subheader] == ["Experiment intake"]
    after = "\n".join(m.value for m in at.markdown)
    assert "efs-hero" in after and "efs-how-grid" in after
    assert not any(b.label == START_LABEL for b in at.button)


def test_intake_stage_is_chat_only(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)

    assert not at.exception
    assert len(at.chat_input) == 1
    assert [s.value for s in at.subheader] == ["Experiment intake"]
    # No form inputs anywhere until the confirm card appears.
    assert len(at.number_input) == 0
    assert len(at.selectbox) == 0
    assert len(at.multiselect) == 0


def test_step_bar_shows_during_intake_with_step_one_active(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)

    assert not at.exception
    html = "\n".join(m.value for m in at.markdown)
    # The bar is visible from the first screen, not only once results exist.
    assert "efs-steps" in html
    assert html.count('class="efs-step active"') == 1
    assert "▶ 1 · Understand" in html
    assert html.count('class="efs-step todo"') == 4


def test_intake_progress_line_uses_plain_field_names(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value(
        "Test a new checkout button on purchase rate. Customers share limited stock."
    ).run()

    assert not at.exception
    captions = "\n".join(c.value for c in at.caption)
    assert "Got so far:" in captions
    assert "number of people" in captions and "smallest lift" in captions
    # No raw schema keys or the old debug label.
    for raw in ("n_users", "minimum_effect_pct", "target_level", "Extracted:"):
        assert raw not in captions
    markdown = "\n".join(m.value for m in at.markdown)
    assert "Extracted:" not in markdown


def test_confirm_card_carries_pre_period_data(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value(
        "Test a new checkout button on purchase rate. Customers share limited stock."
    ).run()
    label = "Do you have past data on the same users (before the test)?"
    idx = [s.label for s in at.selectbox].index(label)
    at.selectbox[idx].set_value("yes")
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()

    assert not at.exception
    assert at.session_state["intake_context"]["pre_period_data"] is True


def test_confirm_card_carries_a_per_period_customer_count(monkeypatch):
    """S8: a per-day customer count reaches the spec as-is, with its basis."""
    turn = {
        "fields": {
            **FULL_FIELDS,
            "metric": "revenue",
            "metric_unit": "USD per restaurant per day",
            "metric_type": "amount",
            "baseline": 4500.0,
            "baseline_period": "day",
            "interference": ["shared_location"],
            "target_level": "location",
            "n_groups": 6,
            "group_label": "restaurant",
            "n_users": 1800,
            "n_users_basis": "day",
        },
        "declined": [],
        "conflicts": [],
        "reply": "I have everything I need — confirm the setup below.",
        "ready": True,
    }
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[turn]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value("Price test across 6 restaurants.").run()
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()

    assert not at.exception
    context = at.session_state["intake_context"]
    assert context["n_users"] == 1800
    assert context["n_users_basis"] == "day"
    assert at.session_state["spec"]["n_users"] == 1800  # not the 50,000 default


def test_missing_key_shows_error_and_no_chat(monkeypatch):
    monkeypatch.setattr(NexusClient, "from_env", lambda **kwargs: None)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()

    assert not at.exception
    assert len(at.chat_input) == 0
    assert any("FIREWORKS_API_KEY" in e.value for e in at.error)


def test_confirm_moves_to_results_page(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    assert at.session_state["stage"] == "results"
    assert len(at.chat_input) == 0  # the transcript is no longer shown
    labels = [b.label for b in at.button]
    assert "Edit setup" in labels and "New experiment" in labels
    assert "Run red team" in labels
    assert len(at.metric) == 4
    headers = [h.value for h in at.header]
    # Section order: Our recommendation -> Crash test -> Show the math ->
    # Red team -> Downloads (crash test and Show the math are collapsed
    # expanders under their own headers).
    assert headers == [
        "Our recommendation",
        "Crash test",
        "Show the math",
        "Red team: we tried to break this recommendation",
        "Downloads",
    ]
    markdown_html = "\n".join(m.value for m in at.markdown)

    # Compact question summary line and the 5-step bar.
    assert "settings confirmed" in markdown_html
    assert "Test a new checkout button on purchase rate." in markdown_html
    for step in ("1 · Understand", "2 · Plan", "3 · Simulate", "4 · Recommend"):
        assert step in markdown_html
    assert "5 · Red team" in markdown_html
    assert 'efs-step todo' in markdown_html  # red team not run yet

    # Our recommendation card: structured, plain language (plain-language.md §6).
    assert 'class="rec-card"' in markdown_html
    assert "✅ Take turns by region, switching every 7 days" in markdown_html
    assert "(switchback, " in markdown_html and "-day turns)" in markdown_html
    assert "show only about 70% of the real effect" in markdown_html
    # Catch-rate sentence from the crash test (10 runs/cell is underpowered here).
    assert (
        "catches a real effect of your size" in markdown_html
        or "too small to reliably catch an effect of your size" in markdown_html
    )
    assert "<b>Do:</b> fix the end date in advance" in markdown_html
    assert (
        "<b>Check before trusting results:</b> the split of region-days is close to 50/50."
        in markdown_html
    )
    assert "Remaining risks" not in markdown_html
    card = markdown_html[markdown_html.index('class="rec-card"') :]
    card = card[: card.index("</div>") + 400]
    for jargon in ("bias", "fpr", "coverage", "p-value", "user_level"):
        assert jargon not in card.lower()

    # Crash test (collapsed): break-even grid, guardrail cards, legend.
    crash = [
        e for e in at.expander
        if e.label.startswith("Show the ✅/⚠️/❌ grid")
    ][0]
    assert crash.proto.expanded is False
    crash_html = "\n".join(m.value for m in crash.markdown)
    assert "How much can go wrong before each design breaks?" in [
        s.value for s in crash.subheader
    ]
    assert "10 pretend experiments per step" in " ".join(c.value for c in crash.caption)
    assert 'class="crash-test"' in crash_html
    assert "Split people" in crash_html and "standard A/B test" in crash_html
    assert "Take turns by region" in crash_html
    assert "If everything goes to plan" in crash_html
    assert "People influence each other" in crash_html
    assert "Effect lingers after switching" in crash_html
    # No risk ratings in this fake intake turn -> the conservative default.
    assert "likely LOW for you" in crash_html
    # (red cells need a design that breaks; covered in test_results_view.py)
    for status in ("green", "amber"):
        assert f"crash-cell {status}" in crash_html
    # Peeking and SRM are guardrail cards, not columns.
    assert 'class="guardrail-card peeking"' in crash_html
    assert 'class="guardrail-card srm"' in crash_html
    assert "Stopping early when it looks good — affects every design the same way" in crash_html
    assert "Some people never get the change — affects every design the same way" in crash_html
    # The fake intake gave no SRM rating -> the conservative "low" wording.
    assert "Sample ratio mismatch is unlikely here" in crash_html
    assert "160%" not in crash_html
    assert "How to read each box" in crash_html
    assert "Never breaks / Works" in crash_html
    # No raw spec keys anywhere on the page.
    rendered = markdown_html + "\n".join(c.value for c in at.caption)
    assert "spillover_leak" not in rendered
    assert "peek_daily" not in rendered
    assert "`carryover`" not in rendered

    # Show the math (collapsed): rationale, raw results, sweeps, settings, log.
    math = [
        e for e in at.expander if e.label.startswith("Raw numbers, sweeps")
    ][0]
    assert math.proto.expanded is False
    math_markdown = "\n".join(m.value for m in math.markdown)
    math_subheaders = [s.value for s in math.subheader]
    assert "Why these simulations" in math_subheaders
    assert "Raw results at the default strengths" in math_subheaders
    assert "Failure intensity sweeps" in math_subheaders
    assert "Routing log" in math_subheaders
    assert len(math.dataframe) >= 1
    assert (
        "**People influence each other** — share of the lift leaking: "
        "5%, 10%, 20%, 30%, 50%" in math_markdown
    )
    # #5: the carryover rows say which block length they used.
    assert (
        "**Effect lingers after switching** — share of the effect lingering: "
        "25%, 50%, 75% (with 1-day turns)" in math_markdown
    )
    raw_spec = _chart_spec(_charts(math)[0])
    assert "Carryover (with 1-day turns)" in raw_spec
    # #15: defaults for failures the plan did not simulate say so.
    settings = [
        df.value for df in math.dataframe if "Setting" in getattr(df.value, "columns", [])
    ][0]
    values = dict(zip(settings["Setting"], settings["Value"], strict=True))
    # #15: whole-number settings show as integers, non-integers keep decimals.
    assert values["Days"] == "21"
    assert values["People"] == "50000"
    assert values["Groups"] == "20"
    assert values["Split"] == "0.5"
    assert values["Spillover leak (default)"] == "0.3"
    assert values["Carryover (default)"] == "0.5"
    assert values["Peeking looks (default)"] == "not simulated"
    assert values["SRM loss (default)"] == "not simulated"
    assert any("Carryover is approximated" in i.value for i in math.info)
    assert any("Designs: Shared supply" in c.value for c in math.caption)

    # Charts replace the long tables; tables sit behind "Show table details".
    charts = _charts(math)
    # Raw results + one per swept failure (spillover, carryover) + block length.
    assert len(charts) >= 4
    metric_box = [s for s in math.selectbox if s.label == "Metric"]
    assert metric_box and metric_box[0].value == "bias_pct"
    assert list(metric_box[0].options) == [
        "Bias %",
        "False-positive rate",
        "Power",
        "Coverage",
    ]
    fpr_toggle = [t for t in math.toggle if t.label == "Show false-positive rate too"]
    assert fpr_toggle and fpr_toggle[0].value is False
    details = [e for e in math.expander if e.label == "Show table details"]
    # Raw results + two sweeps + block length.
    assert len(details) >= 4
    assert all(e.proto.expanded is False for e in details)
    detail_columns = [
        list(df.value.columns) for e in details for df in e.dataframe
    ]
    assert any("Failure mode" in cols for cols in detail_columns)  # raw grid
    assert any("Intensity" in cols for cols in detail_columns)  # sweep tables
    assert any("Block days" in cols for cols in detail_columns)  # block length
    # Settings and the routing log stay as plain tables, outside the expanders.
    nested_ids = {id(df) for e in details for df in e.dataframe}
    top_level_columns = [
        list(df.value.columns) for df in math.dataframe if id(df) not in nested_ids
    ]
    assert ["Setting", "Value"] in top_level_columns

    # Flipping the toggle redraws the sweep charts with the false-positive rate.
    before = [_chart_spec(c) for c in charts]
    fpr_toggle[0].set_value(True).run()
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")][0]
    after = [_chart_spec(c) for c in _charts(math)]
    assert before[0] == after[0]  # the raw-results chart ignores the toggle
    assert before[1:] != after[1:]
    assert not any("False-positive" in spec for spec in before)
    assert all("False-positive" in spec for spec in after[1:])

    # Pre-registration download is offered.
    assert any("Download pre-registration" in b.label for b in at.button) or any(
        "Download pre-registration" in str(el.proto.label)
        for el in at.get("download_button")
    )
    # Plain-language report download (English/Spanish) is offered too.
    assert any(
        "Download plain-language report" in str(el.proto.label)
        for el in at.get("download_button")
    )
    assert any(r.label == "Report language / Idioma del informe" for r in at.radio)
    assert list(at.radio[0].options) == ["English", "Español"]

    # The Plan step chose the designs, failures and sweeps (validated by code).
    plan_result = at.session_state["plan"]
    assert plan_result.source == "model"
    assert plan_result.designs == ["user_level", "switchback"]
    assert plan_result.failures == ["none", "spillover", "carryover"]
    assert "srm" not in plan_result.failures
    assert plan_result.sweeps == ["spillover", "carryover"]
    assert plan_result.preferred_design == "user_level"
    assert plan_result.rationale["designs"].startswith("Shared supply")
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
    # The red team is button-triggered: no model call on page load.
    assert not any(step.startswith("Red team") for step in steps)
    recommend_messages = [m for s, m in fake_nexus.calls if s == "Recommend"][0]
    assert "experiment_context" in recommend_messages[1]["content"]
    assert "sweep_summary" in recommend_messages[1]["content"]


def test_second_opinion_check_line_renders_and_is_logged(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    markdown_html = "\n".join(m.value for m in at.markdown)
    assert "Checked by a second model." in markdown_html
    # The reviewer is one extra Nexus call, logged as step "Review" with the
    # recommendation card in its payload.
    steps = [step for step, _ in fake_nexus.calls]
    assert steps.count("Review") == 1
    review_messages = [m for s, m in fake_nexus.calls if s == "Review"][0]
    payload = json.loads(review_messages[1]["content"])
    assert payload["recommendation_card"]["title"] == RECOMMENDATION["title"]
    assert payload["recommendation_card"]["recommended_design"] == "switchback"
    # Review runs right after Recommend, inside the same recommend_log.
    assert steps.index("Recommend") < steps.index("Review")
    assert at.session_state["review"].source == "passed"


def test_second_opinion_revision_replaces_the_card(monkeypatch):
    fake = _FakeNexus()
    fake.review_text = json.dumps(
        {
            "verdict": "revise",
            "issues": ["the why line does not give the key number"],
            "revised": {
                **RECOMMENDATION,
                "title": "Take turns by region, switching every 5 days",
                "why": "Splitting people 50/50 would show only **about 70% of the real effect**.",
            },
        }
    )
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    markdown_html = "\n".join(m.value for m in at.markdown)
    assert "Take turns by region, switching every 5 days" in markdown_html
    assert "Checked by a second model." in markdown_html
    assert "Second-opinion check" not in markdown_html
    assert "the why line does not give the key number" not in markdown_html
    assert at.session_state["recommendation"].title == (
        "Take turns by region, switching every 5 days"
    )


def test_fallback_plan_shows_reason_caption(monkeypatch):
    fake = _FakeNexus()
    fake.plan_text = "not json"
    _use_fake_nexus(monkeypatch, fake)
    # The fallback plan sweeps peeking + carryover over three designs (the
    # model plan skips peeking), which takes ~85 s on Windows process spawn;
    # ~20 s on Linux CI. 180 s keeps the assertions untouched.
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    plan_result = at.session_state["plan"]
    assert plan_result.source == "fallback"
    assert "ValueError" in plan_result.fallback_reason
    assert plan_result.designs == ["user_level", "switchback", "geo"]  # plan_designs rules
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
    _start_intake(at)
    at.chat_input[0].set_value(
        "Test a new checkout button on purchase rate. Customers share limited stock."
    ).run()
    # interference is shared_supply in FULL_FIELDS, so use a plain user-level
    # turn by editing the plan path: the model plan with only user_level is
    # still feasible for user targeting.
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()

    assert not at.exception
    assert at.session_state["plan"].designs == ["user_level"]
    assert at.session_state["plan"].failures == ["none"]
    # Rationale exists, so "Show the math" appears even with no sweep tables.
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")]
    assert math
    assert not any("Failure intensity sweeps" in m.value for m in math[0].markdown)
    assert not any("Switchback block length" in m.value for m in math[0].markdown)


def test_fallback_recommendation_shows_reason_caption(monkeypatch):
    fake = _FakeNexus()
    fake.recommend_text = "not json"
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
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
    _start_intake(at)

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
    _start_intake(at)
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
    _start_intake(at)
    at.chat_input[0].set_value("Individual users, 15,000 of them.").run()

    assert not at.exception
    reply = at.session_state["chat"][-1]["content"]
    assert "One more thing" in reply
    assert "how many customers or users" in reply
    assert at.session_state["intake"].pending() == ["n_users"]
    assert not any(b.label == "Run simulation" for b in at.button)


def test_confirm_card_waits_when_model_is_not_ready(monkeypatch):
    # Every required field is stored, but the model still wants a turn to
    # clarify something: the confirm card must wait for the answer, and the
    # "Looks complete" button is the way in meanwhile.
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[
        {
            "fields": FULL_FIELDS,
            "declined": [],
            "conflicts": [],
            "reply": "One last check: will you look at results daily?",
            "ready": False,
        },
        {
            "fields": {},
            "declined": [],
            "conflicts": [],
            "reply": "I have everything I need — confirm the setup below.",
            "ready": True,
        },
    ]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value("Here are all the details.").run()

    assert not at.exception
    assert at.session_state["intake"].complete()
    assert at.session_state["chat"][-1]["content"].startswith("One last check")
    assert not any(b.label == "Run simulation" for b in at.button)
    assert any(b.label == "Looks complete: review settings" for b in at.button)

    at.chat_input[0].set_value("No, only at the end.").run()
    assert not at.exception
    assert any(b.label == "Run simulation" for b in at.button)


def test_confirm_card_opens_from_the_looks_complete_button(monkeypatch):
    # Fields complete, model never says ready: the button must open the card
    # so the flow cannot dead-end on a missing ready flag.
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[
        {
            "fields": FULL_FIELDS,
            "declined": [],
            "conflicts": [],
            "reply": "One last check: will you look at results daily?",
            "ready": False,
        },
    ]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value("Here are all the details.").run()

    assert not at.exception
    assert not any(b.label == "Run simulation" for b in at.button)
    button = [b for b in at.button if b.label == "Looks complete: review settings"][0]
    button.click().run()

    assert not at.exception
    assert at.session_state.get("confirm_open") is True
    assert any(b.label == "Run simulation" for b in at.button)


def test_confirm_card_shows_when_ready_even_if_reply_still_asks_a_question(monkeypatch):
    # The model set ready but its reply still asks something. The old "?"
    # check blocked the card forever on any question mark; the ready flag is
    # the only signal now, so the card shows.
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[
        {
            "fields": FULL_FIELDS,
            "declined": [],
            "conflicts": [],
            "reply": "Almost there — should the metric be orders or purchases?",
            "ready": True,
        },
    ]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value("Here are all the details.").run()

    assert not at.exception
    assert at.session_state["intake"].complete()
    assert at.session_state["intake"].ready
    assert any(b.label == "Run simulation" for b in at.button)
    assert not any(b.label == "Looks complete: review settings" for b in at.button)


def test_confirm_card_shows_when_model_is_silent_and_fields_complete(monkeypatch):
    # No reply to wait on and no ready flag: the button opens the card.
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_turns=[{
        "fields": FULL_FIELDS,
        "declined": [],
        "conflicts": [],
        "reply": "",
        "ready": False,
    }]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    at.chat_input[0].set_value("Here are all the details.").run()

    assert not at.exception
    assert at.session_state["intake"].complete()
    assert at.session_state["chat"][-1]["content"].startswith("I have everything I need")
    assert not any(b.label == "Run simulation" for b in at.button)
    button = [b for b in at.button if b.label == "Looks complete: review settings"][0]
    button.click().run()
    assert not at.exception
    assert any(b.label == "Run simulation" for b in at.button)


def test_edit_setup_returns_to_intake_with_chat_intact(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    at.session_state["redteam_report"] = _fake_redteam_report()
    at.session_state["redteam_log"] = _fake_redteam_log()
    chat_before = list(at.session_state["chat"])

    edit = [b for b in at.button if b.label == "Edit setup"][0]
    edit.click().run()

    assert not at.exception
    assert at.session_state["stage"] == "intake"
    assert len(at.chat_input) == 1
    assert at.session_state["chat"] == chat_before
    assert "redteam_report" not in at.session_state
    assert "redteam_log" not in at.session_state
    assert any(b.label == "Run simulation" for b in at.button)


def test_new_experiment_resets_chat_and_results(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _run_intake_to_results(at)
    at.session_state["redteam_report"] = _fake_redteam_report()
    at.session_state["redteam_log"] = _fake_redteam_log()

    new = [b for b in at.button if b.label == "New experiment"][0]
    new.click().run()

    assert not at.exception
    assert at.session_state["stage"] == "landing"
    assert len(at.chat_input) == 0
    assert any(b.label == START_LABEL for b in at.button)
    assert len(at.session_state["chat"]) == 1
    assert at.session_state["intake"].extracted == {}
    assert "spec" not in at.session_state
    assert "recommendation" not in at.session_state
    assert "redteam_report" not in at.session_state
    assert "redteam_log" not in at.session_state
    assert "intake_context" not in at.session_state


def test_model_error_shows_reply_without_crashing(monkeypatch):
    _use_fake_nexus(monkeypatch, _FakeNexus(parse_error=RuntimeError("nexus down")))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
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
    _start_intake(at)
    at.chat_input[0].set_value("Global-only rollout.").run()
    assert at.session_state["intake"].complete()
    run_button = [b for b in at.button if b.label == "Run simulation"][0]
    run_button.click().run()

    assert not at.exception
    assert at.session_state["plan"].designs == []
    subheaders = [s.value for s in at.subheader]
    assert "No runnable design" in subheaders
    assert "Crash-test heatmap" not in subheaders
    bar = [m.value for m in at.markdown if "efs-steps" in m.value]
    assert bar and 'class="efs-step active"' not in bar[0]
    assert bar[0].count('class="efs-step todo"') == 3
    assert any("Global-only rollouts" in w.value for w in at.warning)


def test_srm_guardrail_card_follows_the_intake_risk_rating(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    at.session_state["intake"].risk_ratings["srm"] = {
        "level": "high",
        "why": "old app versions",
    }
    at.run()

    assert not at.exception
    crash = [e for e in at.expander if e.label.startswith("Show the ✅/⚠️/❌ grid")][0]
    crash_html = "\n".join(m.value for m in crash.markdown)
    assert "For your setup: old app versions." in crash_html
    assert "160%" in crash_html
    assert "old app versions · likely HIGH for you" in crash_html


def test_plain_report_download_switches_to_spanish(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    at.radio[0].set_value("Español").run()
    assert not at.exception
    buttons = at.get("download_button")
    report_buttons = [
        el for el in buttons if "Download plain-language report" in str(el.proto.label)
    ]
    assert report_buttons
    assert at.radio[0].value == "Español"


def test_srm_is_a_guardrail_card_not_a_crash_test_column(monkeypatch):
    fake = _FakeNexus()
    fake.plan_text = json.dumps({
        **PLAN,
        "designs": ["user_level"],
        "failures": ["none", "srm"],
    })
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    assert at.session_state["plan"].failures == ["none", "srm"]
    crash = [e for e in at.expander if e.label.startswith("Show the ✅/⚠️/❌ grid")][0]
    crash_html = "\n".join(m.value for m in crash.markdown)
    # srm is not a grid column: it is a red guardrail card under the grid.
    header = crash_html[crash_html.index("<thead>") : crash_html.index("</thead>")]
    assert "Some people never get the change" not in header
    assert 'class="guardrail-card srm"' in crash_html
    assert "Some people never get the change — affects every design the same way" in crash_html


def test_nan_results_render_cant_run(monkeypatch):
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
                "sd_estimate": float("nan"),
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
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    crash = [e for e in at.expander if e.label.startswith("Show the ✅/⚠️/❌ grid")][0]
    crash_html = "\n".join(m.value for m in crash.markdown)
    assert "Can't run with your setup" in crash_html
    assert "crash-cell red" in crash_html


def test_redteam_table_receives_the_crash_table(monkeypatch, fake_nexus):
    import experiment_flight_sim.app_ui as app_ui

    seen = {}
    real = app_ui.redteam_table_html

    def spy(report, group_label="", crash_table=None, risk_ratings=None):
        seen["crash_table"] = crash_table
        seen["risk_ratings"] = risk_ratings
        return real(
            report,
            group_label=group_label,
            crash_table=crash_table,
            risk_ratings=risk_ratings,
        )

    monkeypatch.setattr(app_ui, "redteam_table_html", spy)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    at.session_state["redteam_report"] = _fake_redteam_report()
    at.session_state["redteam_log"] = _fake_redteam_log()
    at.run()

    assert not at.exception
    table = seen.get("crash_table")
    assert table is not None and not table.empty
    assert {"design", "problem", "verdict"} <= set(table.columns)


def test_redteam_section_renders_cached_report_without_model_calls(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    calls_before = len(fake_nexus.calls)
    at.session_state["redteam_report"] = _fake_redteam_report()
    at.session_state["redteam_log"] = _fake_redteam_log()
    at.run()

    assert not at.exception
    # Rendering a cached report never calls the model.
    assert len(fake_nexus.calls) == calls_before
    assert "Red team: we tried to break this recommendation" in [
        h.value for h in at.header
    ]
    assert "Run red team" in [b.label for b in at.button]
    markdown_html = "\n".join(m.value for m in at.markdown)
    # Step 5 is now done.
    assert "efs-step done" in markdown_html
    # Headline and plain-language attack table.
    assert (
        "2 attacks invented · 1 passed our validity check · "
        "1 blind spot found: things to monitor during your test" in markdown_html
    )
    assert 'class="redteam-table"' in markdown_html
    assert "Courier backlog" in markdown_html
    assert "Broke: underestimates the lift by about 30% (bias)" in markdown_html
    # No valid replacement design: amber watch-for note from the mechanism.
    assert (
        "⚠️ No design avoids this. Watch for it: Backlogs slow couriers, so "
        "treated orders fall." in markdown_html
    )
    assert "Attacks choose their own strength" in markdown_html
    # Rejected attack is greyed out with a plain reason.
    assert 'class="attack-rejected"' in markdown_html
    assert "“Regional outage”" in markdown_html
    assert "rejected: didn't change the result" in markdown_html
    table_html = markdown_html[markdown_html.index('class="redteam-table"') :]
    table_html = table_html[: table_html.index("</table>")]
    # Plain words first; the formal term appears only in parentheses.
    plain_table = re.sub(r"\([^)]*\)", "", table_html.lower())
    for jargon in ("bias", "fpr", "coverage", "gate"):
        assert jargon not in plain_table
    # Nexus timing side box from the routing log.
    assert "How the AI did this (Fireworks Nexus routing)" in markdown_html
    # #14: the row names the model the routing log says actually ran.
    assert "Invent attacks · strong-model" in markdown_html
    assert "strong model" not in markdown_html
    assert "one model, one at a time" not in markdown_html
    assert "3.0 s" in markdown_html
    assert "Write 2 simulations · fast models, in parallel" in markdown_html
    assert "4.2 s" in markdown_html
    assert "7.2 s" in markdown_html
    # Technical details (ranked table, raw metrics, rejected errors, timing by
    # served model) stay tucked into a collapsed expander.
    details = [e for e in at.expander if e.label == "Technical details"][0]
    assert details.proto.expanded is False
    ranked = [df.value for df in details.dataframe if "Damage" in df.value.columns]
    assert len(ranked) == 1
    assert ranked[0]["Verdict"].iloc[0] == "broke"
    assert "underestimates the lift by about 30% (bias)" in ranked[0]["Reason"].iloc[0]
    rejected = [df.value for df in details.dataframe if "Attempts" in df.value.columns]
    assert len(rejected) == 1
    assert "moves_results" in rejected[0]["Reason"].iloc[0]
    timing = [df.value for df in details.dataframe if "Served model" in df.value.columns]
    assert len(timing) == 1
    assert set(timing[0]["Served model"]) == {"fast-a", "fast-b"}
    assert timing[0]["Calls"].sum() == 3
    captions = [c.value for c in details.caption]
    assert any("Observational only" in c for c in captions)
    assert any("noise-aware pass limits" in c for c in captions)
    # The red team log is merged into the routing log inside "Show the math".
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")][0]
    log_tables = [df.value for df in math.dataframe if "Step" in df.value.columns]
    assert len(log_tables) == 1
    steps = list(log_tables[0]["Step"])
    assert "Red team: propose" in steps
    assert "Red team: write courier_backlog" in steps
    assert "Red team: retry regional_outage" in steps


def test_break_text_noisy_point_wording():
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
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")][0]
    math_markdown = "\n".join(m.value for m in math.markdown)
    # FULL_FIELDS runs a 21-day test, so 28 looks is dropped (#12): the heading
    # lists exactly what was swept.
    assert (
        "**Stopping early when it looks good** — number of looks over the test: 2, 4, 7, 14"
        in math_markdown
    )
    assert "2, 4, 7, 14, 28" not in math_markdown
    assert "peek_daily" not in math_markdown


def test_carryover_sweep_plots_only_switchback_and_states_the_block_rule(fake_nexus):
    """#19: carryover applies to switchback only; #28: a one-line reason."""
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")][0]
    specs = [_chart_spec(chart) for chart in _charts(math)]
    share_specs = [spec for spec in specs if "Share (%)" in spec]
    # Spillover (both designs) and carryover (switchback only).
    assert len(share_specs) == 2
    both = [spec for spec in share_specs if "User-level" in spec]
    assert len(both) == 1  # spillover still shows both designs
    carryover = next(spec for spec in share_specs if spec not in both)
    assert "Switchback" in carryover and "User-level" not in carryover
    # The block-length recommendation carries its one-line reason.
    captions = [c.value for c in math.caption]
    assert any(
        c.startswith("Recommended ") and "lowest bias" in c
        and "turns of each version" not in c
        for c in captions
    )


def test_llm_switchback_dropped_above_group_cap_skips_block_sweep(monkeypatch):
    fake = _FakeNexus(parse_turns=[{**FULL_TURN, "fields": {**FULL_FIELDS, "n_groups": 60}}])
    fake.plan_text = json.dumps(PLAN)  # model still asks for switchback
    _use_fake_nexus(monkeypatch, fake)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)

    assert not at.exception
    plan_result = at.session_state["plan"]
    assert plan_result.designs == ["user_level"]  # PLAN asked for user_level + switchback
    assert any("Removed switchback" in note for note in plan_result.notes)
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")]
    assert math
    assert not any("Switchback block length" in m.value for m in math[0].markdown)


def test_routing_log_includes_red_team_steps_on_the_run_that_clicks_it(
    monkeypatch, fake_nexus
):
    # Show the math sits above the red team section, so the routing log must
    # be filled after the red team runs in the same script run.
    import experiment_flight_sim.app_ui as app_ui

    def fake_red_team(*args, log=None, **kwargs):
        log._records.extend(_fake_redteam_log().records)
        return _fake_redteam_report()

    monkeypatch.setattr(app_ui, "run_red_team", fake_red_team)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    [b for b in at.button if b.label == "Run red team"][0].click().run()

    assert not at.exception
    math = [e for e in at.expander if e.label.startswith("Raw numbers, sweeps")][0]
    log_tables = [df.value for df in math.dataframe if "Step" in df.value.columns]
    assert len(log_tables) == 1
    steps = list(log_tables[0]["Step"])
    assert "Red team: propose" in steps
    assert steps[-1].startswith("Red team")
    # #11/#29: everything renders exactly once on the run that clicks the
    # button — one Downloads section, one Routing log heading, one log table.
    assert [h.value for h in at.header].count("Downloads") == 1
    assert [s.value for s in at.subheader].count("Routing log") == 1
    assert len(log_tables) == 1
    # One Downloads section holds both download buttons and the language choice.
    download_labels = [str(b.proto.label) for b in at.get("download_button")]
    assert len(download_labels) == 2
    assert any("pre-registration" in label for label in download_labels)
    assert any("plain-language report" in label for label in download_labels)
    assert [r.label for r in at.radio].count("Report language / Idioma del informe") == 1


def test_simulation_timings_survive_cached_reruns(fake_nexus):
    # Reruns hit the simulation cache; the routing log keeps the first,
    # real timings instead of logging ~0 s.
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    first = at.session_state["run_log"]
    first_seconds = [r.seconds for r in first.records]
    at.run()

    assert not at.exception
    assert at.session_state["run_log"] is first
    assert [r.seconds for r in at.session_state["run_log"].records] == first_seconds
    steps = [r.step for r in first.records]
    assert steps[0] == "Simulate"

    # A new experiment clears the stored timings.
    [b for b in at.button if b.label == "New experiment"][0].click().run()
    assert "run_log" not in at.session_state


def test_redteam_memory_errors_never_show_raw_text(fake_nexus):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    _start_intake(at)
    _run_intake_to_results(at)
    report = _fake_redteam_report()
    memory_row = report.attacks[0].rows[0]
    memory_row.update(
        {
            "bias_pct": float("nan"),
            "false_positive_rate": float("nan"),
            "power": float("nan"),
            "ci_coverage": float("nan"),
            "note": "MemoryError: Unable to allocate 14.9 MiB for an array",
        }
    )
    report.attacks[1].error = "MemoryError: Unable to allocate 14.9 MiB for an array"
    at.session_state["redteam_report"] = report
    at.session_state["redteam_log"] = _fake_redteam_log()
    at.run()

    assert not at.exception
    details = [e for e in at.expander if e.label == "Technical details"][0]
    raw = [df.value for df in details.dataframe if "Note" in df.value.columns][0]
    notes = list(raw["Note"].astype(str))
    assert "Couldn't run: the demo server ran out of memory" in notes
    assert not any("MemoryError" in note for note in notes)
    rejected = [df.value for df in details.dataframe if "Attempts" in df.value.columns][0]
    reasons = rejected["Reason"].astype(str).tolist()
    assert "Couldn't run: the demo server ran out of memory" in reasons
    assert not any("MemoryError" in str(v) for v in rejected["Reason"])
