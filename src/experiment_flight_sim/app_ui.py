"""Streamlit app for Preflight Lab.

Two stages:

1. **Intake** — a full-width chat interviews the user and fills the spec.
   Confirming the setup starts the simulation and moves to stage 2.
2. **Results** — a compact summary line and 5-step bar, the structured
   recommendation card, the collapsed break-even crash test (summary.py), the
   red team card, the collapsed "Show the math" section (raw results, sweeps,
   settings, routing log) and a pre-registration download. "Edit setup"
   returns to intake with the chat intact; "New experiment" starts fresh.

The API key is app-hosted: ``FIREWORKS_API_KEY`` comes from Streamlit secrets
in a deployment, falling back to the environment or ``.env`` for local dev.
"""

import html
import os

import pandas as pd
import streamlit as st

from experiment_flight_sim import RoutingLog, run_simulation
from experiment_flight_sim.charts import (
    RAW_METRICS,
    block_length_chart,
    raw_results_chart,
    sweep_chart,
)
from experiment_flight_sim.demo_examples import available_examples, load_example
from experiment_flight_sim.designs import switchback
from experiment_flight_sim.intake import (
    INTERFERENCE_OPTIONS,
    PERIOD_LABELS,
    RISK_KEYS,
    TARGET_LEVELS,
    IntakeSession,
    describe_baseline,
    fallback_question,
    intake_turn,
    n_users_note,
    to_simulation_spec,
)
from experiment_flight_sim.labels import (
    PROBLEM_TITLES,
    design_title,
    format_setting,
)
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.plan import plan as run_plan
from experiment_flight_sim.recommend import (
    DESIGN_LABELS,
    FAILURE_LABELS,
    build_guidance,
    recommend,
    review_recommendation,
)
from experiment_flight_sim.redteam import (
    attack_writing_timing,
    proposal_model,
    redteam_timings,
    run_red_team,
)
from experiment_flight_sim.redteam_score import friendly_note
from experiment_flight_sim.report import plain_report_markdown
from experiment_flight_sim.results_view import (
    catch_rate_sentence,
    crash_test_caption,
    crash_test_html,
    preregistration_markdown,
    question_summary,
    recommendation_html,
    redteam_headline,
    redteam_n_written,
    redteam_table_html,
    redteam_timing_html,
    review_note_html,
    step_bar_html,
    step_states,
)
from experiment_flight_sim.summary import crash_test_summary, guardrails
from experiment_flight_sim.sweeps import (
    FAILURE_SWEEPS,
    block_reason,
    break_even,
    sweep_block_days,
    sweep_cells,
    sweep_summary,
)

# Runs per cell. 200 keeps Monte Carlo noise ~±1.5 points on rates while the
# full grid finishes in seconds; overridable so UI tests run the real engine
# cheaply.
DEFAULT_RUNS = int(os.environ.get("EFS_APP_RUNS", "200"))
DEFAULT_SEED = 42

INTERFERENCE_LABELS = {
    "none": "Nothing shared",
    "shared_supply": "Shared couriers / inventory / capacity",
    "social_ties": "Social ties (friends, peers, networks)",
    "shared_account": "Team or account seats",
    "shared_location": "Shared location (store, city, region)",
    "unknown": "Unknown — treat conservatively",
}
TARGET_LEVEL_LABELS = {
    "user": "Each user",
    "account": "Each account or team",
    "location": "Each store or region",
    "everyone": "Everyone at once",
}
# Plain names for the intake fields in the progress line under the chat (the
# raw keys like ``n_users_basis`` read like a debug dump).
FIELD_LABELS = {
    "business_type": "business",
    "change": "change",
    "metric": "metric",
    "metric_unit": "metric unit",
    "metric_type": "metric type",
    "baseline": "current value",
    "baseline_period": "time period",
    "minimum_effect_pct": "smallest lift",
    "interference": "what's shared",
    "target_level": "assignment level",
    "n_users": "number of people",
    "duration_days": "test length",
    "n_groups": "number of groups",
    "group_label": "group name",
    "group_size": "people per group",
}


def _request_red_team() -> None:
    """Button callback: flag the red team request for the rerun that follows.

    The callback only sets the flag. The red team itself runs in the script
    body before the page is rendered, so the whole page — routing log
    included — is rendered once, top to bottom (#11/#29).
    """
    st.session_state["redteam_requested"] = True


def _field_list(names) -> str:
    """Plain, comma-separated field names; optional context fields are skipped."""
    return ", ".join(FIELD_LABELS[name] for name in names if name in FIELD_LABELS)


# Plain descriptions for the sweep headings in "Show the math" (no raw keys).
SWEEP_PARAM_LABELS = {
    "spillover_leak": "share of the lift leaking",
    "peek_daily": "number of looks over the test",
    "carryover": "share of the effect lingering",
}

INTRO = (
    "Hi! Tell me about the experiment you're thinking of running — what change "
    "are you considering, and on what metric? I'll ask a few follow-ups, then "
    "crash-test designs against simulated failure modes."
)


def _confirm_card_ready(intake: IntakeSession) -> bool:
    """True when the setup can be confirmed.

    Every required field is resolved (extracted or declined), there is no
    unresolved conflict, and the model's last turn said it was ready. The old
    "no question mark in the reply" check is gone: it was brittle (any "?" in
    a statement blocked the card forever with no way forward). When the fields
    are complete but the model has not said ready, the "Looks complete" button
    is the way in, so the flow cannot dead-end.
    """
    return intake.complete() and not intake.conflicts and intake.ready


@st.cache_data(show_spinner=False)
def _run(spec: dict, designs: tuple[str, ...], failures: tuple[str, ...],
         n_runs: int, seed: int) -> pd.DataFrame:
    return run_simulation(spec, list(designs), list(failures), n_runs=n_runs, seed=seed)


@st.cache_data(show_spinner=False)
def _run_sweeps(spec: dict, designs: tuple[str, ...], failures: tuple[str, ...],
                n_runs: int, seed: int, grid_results: pd.DataFrame) -> pd.DataFrame:
    return sweep_cells(
        spec,
        list(designs),
        list(failures),
        n_runs=n_runs,
        seed=seed,
        grid_results=grid_results,
    )


@st.cache_data(show_spinner=False)
def _run_block_sweep(spec: dict, n_runs: int, seed: int,
                     grid_results: pd.DataFrame) -> tuple[pd.DataFrame, int | None, str | None]:
    return sweep_block_days(spec, n_runs=n_runs, seed=seed, grid_results=grid_results)


def _intensity_label(failure: str, value: float) -> str:
    """Human-readable intensity: percents for leaks/carryover, count for looks."""
    if failure == "peeking":
        return f"{int(value)} looks"
    return f"{value * 100:g}%"


def _break_text(failure: str, result: dict) -> str:
    if result["threshold"] is None:
        noisy_at = result.get("noisy_at")
        if noisy_at is not None:
            return (
                "does not break consistently (one noisy point at "
                f"{_intensity_label(failure, float(noisy_at))})"
            )
        return "does not break across the swept range"
    reasons = ", ".join(result["reasons"])
    return f"breaks at {_intensity_label(failure, result['threshold'])} ({reasons})"


def _streamlit_secrets() -> dict[str, str] | None:
    """Return ``st.secrets`` as a plain dict, or ``None`` when unavailable."""
    try:
        return dict(st.secrets)
    except Exception:  # no secrets.toml / running outside Streamlit runtime
        return None


def _reset_experiment() -> None:
    """Clear the chat and results so a fresh intake can begin."""
    st.session_state["chat"] = [{"role": "assistant", "content": INTRO}]
    st.session_state["intake"] = IntakeSession()
    st.session_state["intake_log"] = RoutingLog()
    for key in (
        "spec",
        "designs",
        "failures",
        "preferred_design",
        "plan_notes",
        "plan",
        "plan_log",
        "recommendation",
        "recommend_log",
        "review",
        "redteam_report",
        "redteam_log",
        "intake_context",
        "confirm_open",
        "progress",
        "run_log",
        "redteam_requested",
        "example",
    ):
        st.session_state.pop(key, None)
    st.session_state["stage"] = "landing"


def _load_example(example_id: str) -> None:
    """Open a pre-computed demo example straight on the results page.

    The snapshot holds a full real run (simulation frames, plan, card, review,
    routing logs, red team) built by ``scripts/build_demo_examples.py``. No
    model or simulation calls run on load, so it is instant and works the same
    on the Cloud deployment.
    """
    data = load_example(example_id)
    _reset_experiment()
    st.session_state["chat"] = data["chat"]
    st.session_state["intake"] = data["intake"]
    st.session_state["intake_log"] = data["intake_log"]
    st.session_state["intake_context"] = data["intake_context"]
    st.session_state["spec"] = data["spec"]
    st.session_state["plan"] = data["plan"]
    st.session_state["plan_log"] = data["plan_log"]
    st.session_state["run_log"] = data["run_log"]
    st.session_state["recommendation"] = data["recommendation"]
    st.session_state["recommend_log"] = data["recommend_log"]
    st.session_state["review"] = data["review"]
    st.session_state["redteam_report"] = data["redteam_report"]
    st.session_state["redteam_log"] = data["redteam_log"]
    st.session_state["example"] = data
    progress = {"plan": True, "simulate": True, "recommend": True}
    if data["redteam_report"] is not None:
        progress["redteam"] = True
    st.session_state["progress"] = progress
    st.session_state["stage"] = "results"


# Page-level styling, injected once per run with st.markdown. The hero has
# its own dark gradient so it reads the same on the light and dark Streamlit
# theme; everything else uses translucent blues and the inherited text colour.
APP_CSS = """
<style>
/* Bigger, easier-to-read chat bubbles: the intake is the first thing users see. */
[data-testid="stChatMessageContent"] p,
[data-testid="stChatMessageContent"] li {
    font-size: 1.12rem;
    line-height: 1.55;
}
[data-testid="stChatInputTextArea"] {
    font-size: 1.05rem;
}
/* Landing page hero. */
.efs-hero {
    position: relative;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 24px;
    flex-wrap: wrap;
    background: linear-gradient(135deg, #1b2f73 0%, #3450c4 55%, #5b7cf0 100%);
    color: #ffffff;
    border-radius: 18px;
    padding: 34px 40px;
    margin: 8px 0 22px 0;
    box-shadow: 0 14px 36px rgba(27, 47, 115, 0.30);
}
.efs-hero::before {
    content: "";
    position: absolute;
    inset: 0;
    background-image: radial-gradient(rgba(255, 255, 255, 0.14) 1px, transparent 1px);
    background-size: 22px 22px;
    opacity: 0.55;
    pointer-events: none;
}
.efs-hero::after {
    content: "";
    position: absolute;
    right: -90px;
    top: -110px;
    width: 320px;
    height: 320px;
    background: radial-gradient(circle, rgba(255, 255, 255, 0.22), rgba(255, 255, 255, 0));
    border-radius: 50%;
    pointer-events: none;
}
.efs-hero-text {
    position: relative;
    z-index: 1;
    flex: 1 1 420px;
    max-width: 720px;
}
.efs-hero-kicker {
    font-size: 0.82rem;
    font-weight: 700;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    opacity: 0.85;
    margin-bottom: 10px;
}
.efs-hero-title {
    font-size: 2.15rem;
    line-height: 1.15;
    font-weight: 750;
    color: #ffffff;
    margin: 0 0 12px 0;
    padding: 0;
}
.efs-hero-sub {
    font-size: 1.05rem;
    line-height: 1.55;
    opacity: 0.95;
    margin: 0;
    color: #ffffff;
}
.efs-hero-art {
    position: relative;
    z-index: 1;
    flex: 0 0 auto;
    display: flex;
    justify-content: center;
}
/* "How it works" cards under the hero. */
.efs-how-heading {
    font-size: 1.05rem;
    font-weight: 700;
    letter-spacing: 0.02em;
    margin: 4px 0 10px 0;
}
.efs-how-grid {
    display: flex;
    gap: 12px;
    flex-wrap: wrap;
    margin: 0 0 22px 0;
}
.efs-how-card {
    flex: 1 1 190px;
    background: rgba(79, 111, 216, 0.07);
    border: 1px solid rgba(79, 111, 216, 0.25);
    border-top: 3px solid #4f6fd8;
    border-radius: 12px;
    padding: 14px 16px 16px 16px;
    color: inherit;
}
.efs-how-num {
    font-size: 0.75rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #4f6fd8;
    margin-bottom: 4px;
}
.efs-how-title {
    font-weight: 650;
    font-size: 1rem;
    margin-bottom: 4px;
}
.efs-how-text {
    font-size: 0.9rem;
    line-height: 1.45;
    opacity: 0.85;
}
/* The landing page's main call to action. */
[data-testid="stBaseButton-primary"] {
    font-size: 1.1rem;
    font-weight: 600;
    padding: 0.65rem 1.5rem;
    border-radius: 10px;
    box-shadow: 0 4px 14px rgba(79, 111, 216, 0.35);
}
</style>
"""

# Small inline illustration for the hero: a 3x3 crash-test grid (works /
# breaks past a point / breaks). No external assets, so it works offline and in
# any theme.
_HERO_GRID = (
    ("green", 12, 14, "✓"),
    ("green", 84, 14, "✓"),
    ("amber", 156, 14, "!"),
    ("amber", 12, 72, "!"),
    ("red", 84, 72, "✗"),
    ("amber", 156, 72, "!"),
    ("green", 12, 130, "✓"),
    ("green", 84, 130, "✓"),
    ("green", 156, 130, "✓"),
)
_HERO_COLORS = {
    # verdict -> (fill, stroke, text)
    "green": ("#dcf5e3", "#8fd4a4", "#145a2a"),
    "amber": ("#fff0d1", "#e6c06b", "#7a4a00"),
    "red": ("#fde2e1", "#e3a5a0", "#8a1c1c"),
}
_HERO_ART = (
    '<svg width="230" height="190" viewBox="0 0 230 190" '
    'xmlns="http://www.w3.org/2000/svg" role="img" '
    'aria-label="Crash-test grid illustration">'
    + "".join(
        f'<rect x="{x}" y="{y}" width="62" height="50" rx="10" '
        f'fill="{_HERO_COLORS[kind][0]}" stroke="{_HERO_COLORS[kind][1]}" '
        'stroke-width="1.5"/>'
        for kind, x, y, _ in _HERO_GRID
    )
    + '<g font-family="Arial, Helvetica, sans-serif" font-size="26" '
    'font-weight="700" text-anchor="middle" dominant-baseline="central">'
    + "".join(
        f'<text x="{x + 31}" y="{y + 26}" fill="{_HERO_COLORS[kind][2]}">{sym}</text>'
        for kind, x, y, sym in _HERO_GRID
    )
    + "</g></svg>"
)

LANDING_HTML = """
<div class="efs-hero">
  <div class="efs-hero-text">
    <div class="efs-hero-kicker">✈️ Preflight Lab</div>
    <h1 class="efs-hero-title">Test your experiment plan before you run it.</h1>
    <p class="efs-hero-sub">Describe the experiment you're considering — the
    change, who it reaches, and how you'll measure success. I'll ask a few
    follow-up questions, then run thousands of pretend experiments to find the
    design that will give you a trustworthy answer.</p>
  </div>
  <div class="efs-hero-art">""" + _HERO_ART + """</div>
</div>
<div class="efs-how-heading">How it works</div>
<div class="efs-how-grid">
  <div class="efs-how-card">
    <div class="efs-how-num">01 · Describe</div>
    <div class="efs-how-title">Tell me about your experiment</div>
    <div class="efs-how-text">Answer a few plain-language questions: the change,
    your metric, how many people, and how long the test will run.</div>
  </div>
  <div class="efs-how-card">
    <div class="efs-how-num">02 · Simulate</div>
    <div class="efs-how-title">Crash-test the designs</div>
    <div class="efs-how-text">Thousands of pretend experiments test each design
    against what could go wrong: shared resources, stopping early, lingering
    effects, uneven groups.</div>
  </div>
  <div class="efs-how-card">
    <div class="efs-how-num">03 · Recommend</div>
    <div class="efs-how-title">Get the safest design</div>
    <div class="efs-how-text">One clear recommendation in plain words, with the
    numbers behind it and what to check before you trust the results.</div>
  </div>
  <div class="efs-how-card">
    <div class="efs-how-num">04 · Red team</div>
    <div class="efs-how-title">Try to break it</div>
    <div class="efs-how-text">A strong AI proposes new ways the plan could
    fail, simulates each one, and tells you what would fix it.</div>
  </div>
</div>
"""


def _render_routing_log(logs) -> None:
    """Routing log table plus the step / seconds / tokens totals caption."""
    logs = [log for log in logs if log is not None and len(log)]
    frames = [log.to_dataframe() for log in logs]
    log_df = (
        pd.concat(frames, ignore_index=True)
        if frames
        else pd.DataFrame(columns=["step", "model", "seconds"])
    )
    log_display = log_df.rename(
        columns={
            "step": "Step",
            "model": "Model",
            "seconds": "Seconds",
            "prompt_tokens": "Prompt tokens",
            "completion_tokens": "Completion tokens",
            "total_tokens": "Total tokens",
            "status": "Status",
        }
    )
    st.dataframe(log_display, hide_index=True, width="stretch")
    totals = [log.totals() for log in logs]
    total_steps = sum(t["steps"] for t in totals)
    total_seconds = sum(t["seconds"] for t in totals)
    total_tokens = sum(t["total_tokens"] for t in totals)
    st.caption(f"{total_steps} step(s) · {total_seconds:.2f}s · {total_tokens:,} tokens")


def main() -> None:
    st.set_page_config(
        page_title="Preflight Lab",
        page_icon="✈️",
        layout="wide",
    )
    st.markdown(APP_CSS, unsafe_allow_html=True)

    st.session_state.setdefault("stage", "landing")
    # The landing hero stays on screen once the chat opens below it; the
    # results page keeps its own compact question summary instead.
    if st.session_state["stage"] not in ("landing", "intake"):
        st.title("Preflight Lab")
    if st.session_state["stage"] in ("landing", "intake"):
        st.markdown(LANDING_HTML, unsafe_allow_html=True)

    nexus = NexusClient.from_env(secrets=_streamlit_secrets())
    if nexus is None:
        st.error(
            "**Chat intake is unavailable** — add `FIREWORKS_API_KEY` to the app's "
            "Streamlit secrets (or an environment variable / `.env` file locally) "
            "and reload."
        )
        st.stop()

    if "chat" not in st.session_state:
        _reset_experiment()

    # ---------------------------------------------------------------- stage 0: landing
    if st.session_state["stage"] == "landing":
        if st.button(
            "Start crash-testing your experiment",
            type="primary",
            width="content",
        ):
            st.session_state["stage"] = "intake"
            st.rerun()
        st.caption("Free to try · takes about 2 minutes")
        examples = available_examples()
        if examples:
            st.markdown(
                "**Or open a pre-computed example** — real results from a full "
                "run, loaded instantly."
            )
            example_cols = st.columns(len(examples))
            for col, example in zip(example_cols, examples, strict=False):
                if col.button(
                    f"📄 {example['label']}",
                    key=f"example_{example['id']}",
                    help=example.get("blurb") or None,
                    width="content",
                ):
                    _load_example(example["id"])
                    st.rerun()
        st.stop()

    # ---------------------------------------------------------------- stage 1: intake
    if st.session_state["stage"] == "intake":
        intake = st.session_state["intake"]
        intake_log = st.session_state["intake_log"]

        # The step bar is visible from the start: the interview is step 1.
        st.markdown(
            step_bar_html(["active", "todo", "todo", "todo", "todo"]),
            unsafe_allow_html=True,
        )
        st.subheader("Experiment intake")
        for message in st.session_state["chat"]:
            with st.chat_message(message["role"]):
                st.write(message["content"])

        for conflict in intake.conflicts:
            if conflict.get("source") == "counts":
                st.warning(conflict["question"])
            else:
                st.warning(
                    "Unresolved discrepancy on "
                    f"**{FIELD_LABELS.get(conflict['field'], conflict['field'])}**: earlier "
                    f"“{conflict['previous']}”, now “{conflict['new']}”."
                )

        if intake.extracted or intake.pending():
            filled = _field_list(intake.extracted) or "nothing yet"
            line = f"**Got so far:** {filled}"
            still_needed = _field_list(intake.pending())
            if still_needed:
                line += f" · **still needed:** {still_needed}"
            defaulted_fields = _field_list(intake.declined)
            if defaulted_fields:
                line += f" · **will use a default for:** {defaulted_fields}"
            st.caption(line)

        prompt = st.chat_input("Describe the experiment you want to run…")
        if prompt:
            st.session_state["chat"].append({"role": "user", "content": prompt})
            try:
                result = intake_turn(
                    nexus, st.session_state["chat"], intake, log=intake_log
                )
                intake.update(result)
                reply = result["reply"].strip()
                if intake.complete():
                    reply = reply or "I have everything I need — confirm the setup below."
                else:
                    reply = reply or fallback_question(intake.pending()[0])
                    # The model may claim completion before every required field
                    # is stored; keep asking for what code knows is still missing.
                    if result["ready"]:
                        reply += f" One more thing: {fallback_question(intake.pending()[0])}"
            except ValueError:
                # Usually the model's reply came back empty or cut off, not a
                # problem with the user's wording, so don't ask them to rephrase.
                reply = (
                    "Sorry — I didn't get a usable answer from the model that time. "
                    "Please send your last message again."
                )
            except Exception as exc:  # noqa: BLE001 - show the user, don't crash the app
                reply = f"The model call failed ({exc}). Try again."
            st.session_state["chat"].append({"role": "assistant", "content": reply})
            st.rerun()

        complete_no_conflict = intake.complete() and not intake.conflicts
        if complete_no_conflict and not intake.ready and not st.session_state.get(
            "confirm_open"
        ):
            # Code sees every required field but the model has not said it is
            # ready (it may want another turn, or may just never set the
            # flag): offer a manual way in so the flow cannot dead-end.
            if st.button("Looks complete: review settings"):
                st.session_state["confirm_open"] = True
                st.rerun()

        if complete_no_conflict and (
            intake.ready or st.session_state.get("confirm_open")
        ):
            values = intake.values()
            defaulted = intake.defaults_used()
            with st.form("confirm_intake"):
                st.markdown("**Confirm the setup**")
                if defaulted:
                    st.caption(f"Using defaults for: {', '.join(defaulted)} — edit below.")
                business_type = st.text_input(
                    "Business type", value=str(values["business_type"])
                )
                col1, col2 = st.columns(2)
                metric = col1.text_input("Primary metric", value=str(values["metric"]))
                metric_unit = col2.text_input(
                    "Metric unit", value=str(values["metric_unit"])
                )
                metric_types = ["count", "binary", "amount"]
                metric_type = st.selectbox(
                    "Metric type",
                    options=metric_types,
                    index=metric_types.index(values.get("metric_type") or "count"),
                )
                col1, col2 = st.columns(2)
                if metric_type == "binary":
                    baseline = col1.number_input(
                        "Baseline (share today, e.g. 0.10 = 10%)", min_value=0.0,
                        max_value=1.0, value=float(values["baseline"]), step=0.01,
                        format="%.3f",
                    )
                else:
                    baseline = col1.number_input(
                        "Baseline (metric value today)", min_value=0.0001,
                        max_value=1_000_000.0, value=float(values["baseline"]),
                        step=0.05, format="%.2f",
                    )
                effect = col2.number_input(
                    "Smallest lift worth detecting (%)", min_value=0.1, max_value=50.0,
                    value=abs(float(values["minimum_effect_pct"])), step=0.5,
                )
                periods = list(PERIOD_LABELS)
                baseline_period = st.selectbox(
                    "Baseline period",
                    options=periods,
                    index=periods.index(values.get("baseline_period") or "week"),
                    format_func=lambda p: PERIOD_LABELS[p],
                )
                st.caption(
                    describe_baseline(
                        float(values["baseline"]),
                        str(values.get("baseline_period") or "week"),
                        int(values["duration_days"]),
                        str(values.get("metric_type") or "count"),
                    )
                )
                interference_options = [*INTERFERENCE_OPTIONS, "unknown"]
                default_interference = [
                    v for v in (values.get("interference") or ["unknown"])
                    if v in interference_options
                ] or ["unknown"]
                interference = st.multiselect(
                    "What is shared between users (interference)",
                    options=interference_options,
                    default=default_interference,
                    format_func=lambda v: INTERFERENCE_LABELS.get(v, v),
                    help="Shared couriers or inventory, social ties, team accounts, "
                    "a physical location, or none.",
                )
                target_level = st.selectbox(
                    "Finest level the change can be assigned at",
                    options=list(TARGET_LEVELS),
                    index=list(TARGET_LEVELS).index(values.get("target_level") or "user"),
                    format_func=lambda t: TARGET_LEVEL_LABELS.get(t, t),
                )
                pre_options = ["unknown", "yes", "no"]
                pre_labels = {
                    "unknown": "Not mentioned / not sure",
                    "yes": "Yes",
                    "no": "No",
                }
                raw_pre = values.get("pre_period_data")
                pre_default = (
                    "yes" if raw_pre is True else ("no" if raw_pre is False else "unknown")
                )
                pre_period = st.selectbox(
                    "Do you have past data on the same users (before the test)?",
                    options=pre_options,
                    index=pre_options.index(pre_default),
                    format_func=lambda v: pre_labels[v],
                    help="Needed to test the CUPED design (using past behavior to "
                    "need fewer people).",
                )
                col1, col2, col3 = st.columns(3)
                n_users = col1.number_input(
                    "Users in the test", min_value=1, max_value=100_000_000,
                    value=int(values["n_users"]), step=1_000,
                )
                # Never silently run on the default headcount or on a per-day
                # figure nobody explained (S8): say what the number is.
                users_note = n_users_note(values, defaulted=defaulted)
                if users_note:
                    col1.caption(users_note)
                n_groups = col2.number_input(
                    "Number of groups", min_value=1, max_value=100_000,
                    value=int(values.get("n_groups") or 1), step=1,
                )
                group_size = col3.number_input(
                    "Users per group", min_value=1, max_value=1_000_000,
                    value=int(values.get("group_size") or n_users), step=100,
                )
                group_label = st.text_input(
                    "What the groups are called (city, store, company…)",
                    value=str(values.get("group_label") or ""),
                )
                days = st.number_input(
                    "Duration (days)", min_value=1, max_value=90,
                    value=int(values["duration_days"]), step=1,
                )
                if metric_type != "count":
                    st.caption(
                        "The simulation engine currently models count metrics; "
                        "binary and amount metrics are recorded but results are approximate."
                    )
                if st.form_submit_button("Run simulation", type="primary"):
                    # A number the user typed on the card is a plain total; a
                    # per-period basis only survives when the count is unchanged.
                    n_users_basis = (
                        str(values.get("n_users_basis") or "total")
                        if int(n_users) == int(values["n_users"])
                        else "total"
                    )
                    confirmed = {
                        "business_type": business_type.strip(),
                        "change": str(values["change"]),
                        "metric": metric.strip(),
                        "metric_unit": metric_unit.strip(),
                        "metric_type": metric_type,
                        "baseline": float(baseline),
                        "baseline_period": baseline_period,
                        "minimum_effect_pct": float(effect),
                        "interference": list(interference),
                        "interference_note": str(values.get("interference_note") or ""),
                        "pre_period_data": {"yes": True, "no": False}.get(pre_period),
                        "target_level": target_level,
                        "n_users": int(n_users),
                        "n_users_basis": n_users_basis,
                        "n_groups": int(n_groups),
                        "group_size": int(group_size),
                        "group_label": group_label.strip(),
                        "duration_days": int(days),
                    }
                    st.session_state["spec"] = to_simulation_spec(confirmed)
                    st.session_state["intake_context"] = confirmed
                    for key in (
                        "plan",
                        "plan_log",
                        "designs",
                        "preferred_design",
                        "plan_notes",
                        "recommendation",
                        "recommend_log",
                        "review",
                        "redteam_report",
                        "redteam_log",
                        "progress",
                        "run_log",
                        "redteam_requested",
                        "example",
                    ):
                        st.session_state.pop(key, None)
                    st.session_state["chat"].append(
                        {"role": "assistant", "content": "Confirmed — running the simulation."}
                    )
                    st.session_state["stage"] = "results"
                    st.rerun()

        st.stop()

    # ---------------------------------------------------------------- stage 2: results
    spec = dict(st.session_state["spec"])
    intake_context = st.session_state.get("intake_context") or {}
    group_label = str(intake_context.get("group_label") or "")
    # A pre-computed demo example (landing-page button): the stored simulation
    # frames replace the local simulation and the stored plan/card/review/red
    # team replace the model calls, so the page opens instantly on Cloud too.
    example = st.session_state.get("example")

    # Which long-running stages already finished in this session (cleared when
    # a new setup is confirmed or the experiment is reset). Drives the step
    # bar so it shows the stage running now and does not flash on reruns.
    progress = st.session_state.setdefault("progress", {})

    # ---- compact question summary + 5-step bar, shown before the long steps
    chat = st.session_state.get("chat") or []
    user_messages = [m["content"] for m in chat if m.get("role") == "user"]
    first_message = user_messages[0] if user_messages else ""
    st.markdown(
        '<div class="efs-question" style="background:#f4f6fb;border:1px solid #d9e0ef;'
        'border-radius:8px;padding:8px 12px;font-size:0.9rem;margin-bottom:8px;">'
        f"💬 {html.escape(question_summary(first_message, len(user_messages) - 1))}"
        "</div>",
        unsafe_allow_html=True,
    )
    if example is not None:
        run_date = str((example.get("meta") or {}).get("generated_at") or "")[:10]
        st.caption(
            "Pre-computed example — a full real run saved on "
            f"{run_date or 'an earlier date'} (loads instantly; no live "
            "simulation or model calls). Use **New experiment** to run your own."
        )
    redteam_report = st.session_state.get("redteam_report")
    redteam_log = st.session_state.get("redteam_log")
    if redteam_report is not None:
        progress.setdefault("redteam", True)
    step_placeholder = st.empty()

    def _show_steps() -> None:
        """Redraw the step bar for the stage running now (and on every rerun)."""
        plan_now = st.session_state.get("plan")
        simulated = (
            len(plan_now.designs) * len(plan_now.failures) * DEFAULT_RUNS
            if plan_now is not None
            else 0
        )
        redteam_state = (
            "active"
            if progress.get("redteam") == "running"
            else ("done" if progress.get("redteam") is True else "todo")
        )
        step_placeholder.markdown(
            step_bar_html(
                step_states(
                    plan_done=progress.get("plan") is True,
                    simulate_done=progress.get("simulate") is True,
                    recommend_done=progress.get("recommend") is True,
                    redteam=redteam_state,
                ),
                simulated,
            ),
            unsafe_allow_html=True,
        )

    _show_steps()  # Understand done, Plan active on a first run

    plan_result = st.session_state.get("plan")
    if plan_result is not None:
        progress.setdefault("plan", True)
    else:
        plan_log = RoutingLog()
        with st.spinner("Planning the simulations…"):
            plan_result = run_plan(intake_context, nexus=nexus, log=plan_log)
        st.session_state["plan"] = plan_result
        st.session_state["plan_log"] = plan_log
        progress["plan"] = True
    plan_log = st.session_state.get("plan_log")
    designs = tuple(plan_result.designs)
    failures = tuple(plan_result.failures)
    preferred_design = plan_result.preferred_design
    plan_notes = list(plan_result.notes)

    if not designs:
        # Nothing to simulate: leave steps 3-5 grey rather than "running".
        step_placeholder.markdown(
            step_bar_html(["done", "done", "todo", "todo", "todo"]),
            unsafe_allow_html=True,
        )
        st.subheader("No runnable design")
        for note in plan_notes:
            st.warning(note)
        st.caption(
            "No numbers are shown because this setup has no design the simulator "
            "can run yet."
        )
        st.stop()

    _show_steps()  # Plan done, Simulate active (all done on a later rerun)
    # The simulations are cached, so on any later rerun (a toggle, the red
    # team button) they return instantly. Time them only on the first pass
    # for this setup and keep that log, so the routing log shows the real
    # simulation seconds instead of ~0 s cache hits.
    if example is not None:
        results = example["results"]
        sweeps = example["sweeps"]
        block_table = example["block_sweep"]
        best_block = example["best_block"]
        block_note = example["block_note"]
        progress["simulate"] = True
    else:
        first_simulation = progress.get("simulate") is not True
        run_log = RoutingLog()
        with st.spinner("Running simulations…"):
            with run_log.step("Simulate", model="local Python"):
                results = _run(spec, designs, failures, DEFAULT_RUNS, DEFAULT_SEED)
            if plan_result.sweeps:
                with run_log.step("Sweep", model="local Python"):
                    sweeps = _run_sweeps(
                        spec,
                        designs,
                        tuple(plan_result.sweeps),
                        DEFAULT_RUNS,
                        DEFAULT_SEED,
                        results,
                    )
            else:
                sweeps = pd.DataFrame()
            block_table = pd.DataFrame()
            best_block = None
            block_note = None
            if "switchback" in designs:
                with run_log.step("Block sweep", model="local Python"):
                    block_table, best_block, block_note = _run_block_sweep(
                        spec, DEFAULT_RUNS, DEFAULT_SEED, results
                    )
        progress["simulate"] = True
        if first_simulation or "run_log" not in st.session_state:
            st.session_state["run_log"] = run_log
    run_log = st.session_state["run_log"]
    _show_steps()  # Simulate done, Recommend active

    block_sweep_context = (
        {
            "description": (
                "Switchback carryover bias at each tested block length; "
                "block_days is the length of one block in days."
            ),
            "table": block_table.to_dict("records"),
            "recommended_block_days": best_block,
            "note": block_note,
        }
        if not block_table.empty
        else None
    )

    # Crash test verdicts and intake risk ratings are computed before the
    # Recommend step: the design choice must follow them (never a design that
    # breaks at the smallest amount of a likely problem; power decides when
    # everything is too small to detect), and the card text must match.
    intake_session = st.session_state.get("intake")
    risk_ratings = (
        {key: intake_session.risk_rating(key) for key in RISK_KEYS}
        if intake_session is not None
        else None
    )
    crash = crash_test_summary(
        results,
        sweeps,
        DEFAULT_RUNS,
        best_block_days=best_block,
        block_sweep=block_table if not block_table.empty else None,
        group_label=group_label,
        risk_ratings=risk_ratings,
    )

    recommendation = st.session_state.get("recommendation")
    review = st.session_state.get("review")
    if recommendation is not None:
        progress.setdefault("recommend", True)
    if recommendation is None:
        recommend_log = RoutingLog()
        recommend_context = {
            **intake_context,
            # The user's own messages (all of them): the only evidence allowed
            # for an "eligible" / eligibility-filter claim in the card (#10).
            "user_text": " ".join(user_messages),
            "plan_notes": plan_notes,
            "plan_rationale": plan_result.rationale,
            "block_sweep": block_sweep_context,
        }
        sweep_rows = sweep_summary(sweeps) if not sweeps.empty else None
        guidance = build_guidance(
            results,
            crash=crash,
            risk_ratings=risk_ratings,
            spec=spec,
            context=recommend_context,
            sweeps=sweeps,
        )
        with st.spinner("Writing recommendation…"):
            recommendation = recommend(
                spec,
                list(designs),
                list(failures),
                results,
                nexus=nexus,
                log=recommend_log,
                preferred_design=preferred_design,
                context=recommend_context,
                sweep_summary=sweep_rows,
                guidance=guidance,
            )
        if recommendation.source == "model":
            with st.spinner("Second-opinion check…"):
                review = review_recommendation(
                    recommendation,
                    spec,
                    list(designs),
                    list(failures),
                    results,
                    nexus=nexus,
                    log=recommend_log,
                    preferred_design=preferred_design,
                    context=recommend_context,
                    sweep_summary=sweep_rows,
                    guidance=guidance,
                )
            recommendation = review.recommendation or recommendation
        st.session_state["recommendation"] = recommendation
        st.session_state["recommend_log"] = recommend_log
        st.session_state["review"] = review
        progress["recommend"] = True
    _show_steps()  # Recommend done; Red team stays to do until the button is used

    # Red team (user-triggered). The button's callback only flags the request;
    # the run happens here, before the page renders, so every section below —
    # including the routing log inside Show the math — is rendered once with
    # the complete log (#11/#29). Step 5 still lights up while it runs.
    if st.session_state.pop("redteam_requested", False):
        redteam_log = RoutingLog()
        progress["redteam"] = "running"
        _show_steps()
        with st.spinner("Writing and testing attacks…"):
            redteam_report = run_red_team(
                spec,
                recommendation.design,
                list(designs),
                results,
                nexus=nexus,
                log=redteam_log,
                plan_context={
                    "rationale": plan_result.rationale,
                    "notes": plan_notes,
                },
            )
        st.session_state["redteam_report"] = redteam_report
        st.session_state["redteam_log"] = redteam_log
        progress["redteam"] = True
        _show_steps()

    # Crash test (break-even grid + guardrails) and the recommendation card.
    guards = guardrails(
        spec,
        sweeps,
        DEFAULT_RUNS,
        design=recommendation.design,
        risk_ratings=risk_ratings,
    )
    rec_block_days = best_block if recommendation.design == "switchback" else None
    rec_none = crash[
        (crash["design"] == recommendation.design) & (crash["problem"] == "none")
    ]
    catch_sentence = catch_rate_sentence(
        rec_none.iloc[0].to_dict() if len(rec_none) else None
    )

    # ---- navigation
    nav1, nav2, _ = st.columns([1, 1, 4])
    if nav1.button("Edit setup", width="content"):
        st.session_state["stage"] = "intake"
        st.session_state.pop("example", None)
        st.session_state.pop("recommendation", None)
        st.session_state.pop("review", None)
        st.session_state.pop("redteam_report", None)
        st.session_state.pop("redteam_log", None)
        progress.pop("recommend", None)
        progress.pop("redteam", None)
        st.rerun()
    if nav2.button("New experiment", width="content"):
        _reset_experiment()
        st.rerun()

    # ---- 1. Our recommendation
    st.header("Our recommendation")
    st.markdown(
        recommendation_html(
            {
                "title": recommendation.title,
                "why": recommendation.why,
                "do": list(recommendation.do),
                "check": recommendation.check,
            },
            recommendation.design,
            group_label=group_label,
            block_days=rec_block_days,
            catch_sentence=catch_sentence,
        ),
        unsafe_allow_html=True,
    )
    if review is not None:
        st.markdown(review_note_html(review), unsafe_allow_html=True)
    if recommendation.source == "fallback":
        reason = recommendation.fallback_reason or "model unavailable"
        st.caption(f"Deterministic fallback — {reason}")

    # ---- 2. Crash test (collapsed): break-even grid + guardrails + legend
    st.divider()
    st.header("Crash test")
    st.caption(
        "How much can go wrong before each design breaks? Open the grid to see "
        "every design against what could go wrong."
    )
    with st.expander(
        "Show the ✅/⚠️/❌ grid for every design × what could go wrong",
        expanded=False,
    ):
        st.subheader("How much can go wrong before each design breaks?")
        st.caption(crash_test_caption(DEFAULT_RUNS))
        st.markdown(
            crash_test_html(
                crash,
                guards,
                group_label=group_label,
                interference=intake_context.get("interference"),
                n_runs=DEFAULT_RUNS,
                risk_ratings=risk_ratings,
            ),
            unsafe_allow_html=True,
        )

    # ---- 3. Show the math (collapsed): raw results, sweeps, settings, routing log
    st.divider()
    st.header("Show the math")
    with st.expander(
        "Raw numbers, sweeps, simulation settings, full routing log",
        expanded=False,
    ):
        if plan_result.source == "fallback":
            reason = plan_result.fallback_reason or "model unavailable"
            st.caption(f"Deterministic fallback plan — {reason}")
        if plan_result.rationale:
            st.subheader("Why these simulations")
            designs_reason = plan_result.rationale.get("designs")
            if designs_reason:
                st.caption(f"Designs: {designs_reason}")
            for failure, reason in (
                plan_result.rationale.get("failures_included") or {}
            ).items():
                st.caption(f"Included {FAILURE_LABELS.get(failure, failure)}: {reason}")
            for failure, reason in (
                plan_result.rationale.get("failures_left_out") or {}
            ).items():
                st.caption(f"Left out {FAILURE_LABELS.get(failure, failure)}: {reason}")
        for note in plan_notes:
            st.info(note)

        st.subheader("Settings")
        cells = len(designs) * len(failures)
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Cells", cells)
        col2.metric("Simulated experiments", f"{cells * DEFAULT_RUNS:,}")
        col3.metric("True effect", f"{spec['true_effect'] * 100:.1f}%")
        col4.metric("Runs per cell", f"{DEFAULT_RUNS:,}")
        if intake_context:
            st.caption(
                describe_baseline(
                    float(intake_context["baseline"]),
                    str(intake_context["baseline_period"]),
                    int(intake_context["duration_days"]),
                    str(intake_context["metric_type"]),
                )
            )
        # A default strength only means something when the plan simulated that
        # failure; otherwise say so instead of showing a number that was never
        # used (#15).
        simulated_failures = set(failures)

        def _default_value(failure: str, key: str):
            return spec.get(key) if failure in simulated_failures else "not simulated"

        settings_rows = [
            ("Days", format_setting(spec.get("days"))),
            ("People", format_setting(spec.get("n_users"))),
            ("Groups", format_setting(spec.get("n_regions"))),
            ("Split", format_setting(spec.get("split"))),
            (
                "Spillover leak (default)",
                format_setting(_default_value("spillover", "spillover_leak")),
            ),
            (
                "Peeking looks (default)",
                format_setting(_default_value("peeking", "peek_daily")),
            ),
            (
                "Carryover (default)",
                format_setting(_default_value("carryover", "carryover")),
            ),
            (
                "SRM loss (default)",
                format_setting(_default_value("srm", "srm_loss")),
            ),
            ("Seed", format_setting(DEFAULT_SEED)),
        ]
        # Plain strings throughout: "not simulated" next to numbers would make
        # Arrow coerce the Value column to text with a warning.
        settings_table = pd.DataFrame(settings_rows, columns=["Setting", "Value"]).astype(str)
        st.dataframe(
            settings_table,
            width="stretch",
            hide_index=True,
        )

        # The carryover rows were simulated at the spec's block length (the
        # switchback default unless the spec sets block_days). Label them with
        # that length so the raw chart and sweep say which turns they used (#5).
        carryover_block = int(spec.get("block_days", switchback.BLOCK_DAYS))
        carryover_turns = f"with {carryover_block}-day turns"
        raw_failure_labels = {
            **FAILURE_LABELS,
            "carryover": f"{FAILURE_LABELS['carryover']} ({carryover_turns})",
        }

        if not results.empty:
            st.subheader("Raw results at the default strengths")
            st.caption(
                "One row per design × failure mode. These are the numbers behind "
                "the crash test before the step-by-step sweeps."
            )
            raw_grid = results[
                [
                    "design",
                    "failure",
                    "bias_pct",
                    "false_positive_rate",
                    "power",
                    "ci_coverage",
                    "note",
                ]
            ].copy()
            raw_grid["design"] = raw_grid["design"].map(DESIGN_LABELS)
            raw_grid["failure"] = raw_grid["failure"].map(raw_failure_labels)
            raw_grid.columns = [
                "Design",
                "Failure mode",
                "Bias %",
                "False-positive rate",
                "Power",
                "Coverage",
                "Note",
            ]
            metric = st.selectbox(
                "Metric",
                options=list(RAW_METRICS),
                format_func=RAW_METRICS.get,
                key="raw_metric",
            )
            st.altair_chart(
                raw_results_chart(
                    results,
                    metric=metric,
                    design_labels=DESIGN_LABELS,
                    failure_labels=raw_failure_labels,
                    n_runs=DEFAULT_RUNS,
                ),
                width="stretch",
            )
            st.caption(
                "Thin vertical lines show the simulation's noise (±2 standard errors): "
                "a design whose line crosses 0 may not be biased at all."
            )
            with st.expander("Show table details", expanded=False):
                st.dataframe(raw_grid, width="stretch", hide_index=True)

        show_fpr = False

        if not sweeps.empty:
            st.subheader("Failure intensity sweeps")
            st.caption(
                "Each failure mode swept over a range of intensities. A design breaks "
                "when bias reaches 5% of the true effect, or the false-positive rate / "
                "coverage leave the Monte Carlo-aware band around 5% / 95% (the band "
                "widens at fewer runs). Break-even is the lowest intensity from which "
                "every higher intensity also fails."
            )
            show_fpr = st.toggle("Show false-positive rate too", key="show_fpr")
            if show_fpr:
                st.caption(
                    "Solid lines show bias %; dashed lines show the false-positive rate %."
                )
            st.caption(
                "Thin vertical lines show the simulation's noise (±2 standard errors): "
                "a design whose line crosses 0 may not be biased at all."
            )
            for failure, (param, _values) in FAILURE_SWEEPS.items():
                group = sweeps[sweeps["failure"] == failure]
                if failure == "carryover":
                    # Only a switchback varies treatment over time; the other
                    # designs are already "Doesn't apply" in the grid (#19).
                    group = group[group["design"] == "switchback"]
                if group.empty:
                    continue
                # What was actually swept (peeking drops looks beyond the
                # test length, #12).
                swept_values = sorted(float(v) for v in group["intensity"].unique())
                if failure == "peeking":
                    values_text = ", ".join(str(int(v)) for v in swept_values)
                else:
                    values_text = ", ".join(f"{v * 100:g}%" for v in swept_values)
                param_label = SWEEP_PARAM_LABELS.get(param, param)
                heading = PROBLEM_TITLES.get(failure, failure)
                turns_note = f" ({carryover_turns})" if failure == "carryover" else ""
                st.markdown(
                    f"**{heading}** — {param_label}: {values_text}{turns_note}"
                )
                for design in designs:
                    part = group[group["design"] == design]
                    if part.empty:
                        continue
                    st.caption(
                        f"{DESIGN_LABELS.get(design, design)}: "
                        + _break_text(failure, break_even(part))
                    )
                table = group.copy()
                table["intensity"] = table["intensity"].map(
                    lambda v, f=failure: _intensity_label(f, float(v))
                )
                table["design"] = table["design"].map(DESIGN_LABELS)
                table["reasons"] = table["reasons"].map(
                    lambda r: ", ".join(r) if isinstance(r, list) else r
                )
                table = table[
                    [
                        "design",
                        "intensity",
                        "bias_pct",
                        "false_positive_rate",
                        "power",
                        "ci_coverage",
                        "breaks",
                        "reasons",
                    ]
                ]
                table.columns = [
                    "Design",
                    "Intensity",
                    "Bias %",
                    "False-positive rate",
                    "Power",
                    "Coverage",
                    "Breaks",
                    "Reason",
                ]
                st.altair_chart(
                    sweep_chart(
                        group,
                        failure,
                        show_fpr=show_fpr,
                        design_labels=DESIGN_LABELS,
                        n_runs=DEFAULT_RUNS,
                    ),
                    width="stretch",
                )
                with st.expander("Show table details", expanded=False):
                    st.dataframe(table, width="stretch", hide_index=True)

        if not block_table.empty:
            st.subheader("Switchback block length")
            st.caption(
                "Switchback is tested at several block lengths; the bias is "
                "the carryover bias at that length."
            )
            block_display = block_table[
                [
                    "block_days",
                    "bias_pct",
                    "power",
                    "ci_coverage",
                    "false_positive_rate",
                ]
            ].copy()
            block_display.columns = [
                "Block days",
                "Bias %",
                "Power",
                "Coverage",
                "False-positive rate",
            ]
            st.altair_chart(
                block_length_chart(
                    block_table,
                    best_block_days=best_block,
                    show_fpr=show_fpr,
                    n_runs=DEFAULT_RUNS,
                ),
                width="stretch",
            )
            with st.expander("Show table details", expanded=False):
                st.dataframe(block_display, width="stretch", hide_index=True)
            if best_block is not None:
                st.caption(block_reason(block_table, best_block))
            if block_note:
                st.caption(block_note)

        st.subheader("Routing log")
        # Rendered inline, once: the red team (when requested) already ran
        # above, so this log already holds its steps (#11/#29).
        _render_routing_log(
            [
                st.session_state.get("intake_log"),
                plan_log,
                run_log,
                st.session_state.get("recommend_log"),
                st.session_state.get("redteam_log"),
            ]
        )

    # ---- 4. Red team
    st.divider()
    st.header("Red team: we tried to break this recommendation")
    st.caption(
        "A strong model proposes ways the recommended design could fail that "
        "the crash test hasn't covered yet. Fast models write each attack as a "
        "small simulation module; only attacks that pass the automatic checks "
        "and change the results are scored against each design."
    )
    # The callback only flags the request; the run happens before the page
    # renders (see the results stage above).
    st.button("Run red team", width="content", on_click=_request_red_team)
    if redteam_report is not None:
        if redteam_report.status != "ok":
            st.info(
                "Red team unavailable: "
                f"{friendly_note(redteam_report.reason) or 'no attacks'}"
            )
        else:
            headline = redteam_headline(
                redteam_report,
                group_label=group_label,
                crash_table=crash,
                risk_ratings=risk_ratings,
            )
            st.markdown(f"**{headline}**")
            table_col, timing_col = st.columns([2.2, 1])
            with table_col:
                st.markdown(
                    redteam_table_html(
                        redteam_report,
                        group_label=group_label,
                        crash_table=crash,
                        risk_ratings=risk_ratings,
                    ),
                    unsafe_allow_html=True,
                )
                if redteam_report.skipped_designs:
                    st.caption(
                        "Not simulated yet, so not scored: "
                        + ", ".join(
                            f"{design_title(d, group_label)} ({d})"
                            for d in redteam_report.skipped_designs
                        )
                    )
                if redteam_report.rejected_ideas:
                    st.caption(
                        "Ideas dropped because they repeat a failure already simulated: "
                        + ", ".join(
                            str(item["slug"] or "?")
                            for item in redteam_report.rejected_ideas
                        )
                    )
            with timing_col:
                timings = redteam_timings(redteam_report, redteam_log)
                st.markdown(
                    redteam_timing_html(
                        timings,
                        redteam_n_written(redteam_log, redteam_report),
                        proposal_model=proposal_model(redteam_log),
                    ),
                    unsafe_allow_html=True,
                )
            with st.expander("Technical details", expanded=False):
                ranked = redteam_report.ranked()
                if not ranked.empty:
                    st.markdown("**Ranked attacks (result on the recommended design)**")
                    st.caption(
                        "Each attack is scored against the same design with no failure, "
                        "using the noise-aware pass limits from the sweeps. Verdicts: "
                        "broke (outside a limit by more than the baseline already was), "
                        "held, or couldn't score (the attack misbehaved or the design "
                        "can't run this setup). Damage is the largest excess over the "
                        "limits as a multiple of the limit; it only orders the table."
                    )
                    ranked_table = ranked[
                        [
                            "title",
                            "mechanism",
                            "design",
                            "bias_pct",
                            "false_positive_rate",
                            "ci_coverage",
                            "verdict",
                            "reason",
                            "damage",
                        ]
                    ].copy()
                    ranked_table["design"] = ranked_table["design"].map(DESIGN_LABELS)
                    ranked_table.columns = [
                        "Attack",
                        "Mechanism",
                        "Design scored",
                        "Bias %",
                        "False-positive rate",
                        "Coverage",
                        "Verdict",
                        "Reason",
                        "Damage",
                    ]
                    st.dataframe(ranked_table, width="stretch", hide_index=True)
                metrics = redteam_report.metrics()
                if not metrics.empty:
                    raw = metrics[
                        [
                            "attack_title",
                            "design",
                            "bias_pct",
                            "false_positive_rate",
                            "power",
                            "ci_coverage",
                            "note",
                        ]
                    ].copy()
                    raw["design"] = raw["design"].map(DESIGN_LABELS)
                    # #7: never show a raw "MemoryError: ..." note to users.
                    raw["note"] = raw["note"].map(friendly_note)
                    raw.columns = [
                        "Attack",
                        "Design",
                        "Bias %",
                        "False-positive rate",
                        "Power",
                        "Coverage",
                        "Note",
                    ]
                    st.markdown("**Raw results per attack and design**")
                    st.dataframe(raw, width="stretch", hide_index=True)
                rejected = [
                    a
                    for a in redteam_report.unique_attacks()
                    if a.status == "rejected"
                ]
                if rejected:
                    st.markdown("**Rejected attacks (error detail)**")
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "Attack": attack.idea.title,
                                    "Attempts": attack.attempts,
                                    "Reason": friendly_note(attack.error)
                                    or "validation failed",
                                }
                                for attack in rejected
                            ]
                        ),
                        width="stretch",
                        hide_index=True,
                    )
                timing = attack_writing_timing(redteam_log)
                if not timing.empty:
                    st.markdown("**Attack-writing time by served model**")
                    st.caption(
                        "Observational only: Nexus Auto chooses the model per call, so "
                        "this is what actually ran, not a controlled comparison."
                    )
                    timing_display = timing.rename(
                        columns={
                            "model": "Served model",
                            "calls": "Calls",
                            "seconds": "Seconds",
                            "mean_seconds": "Mean seconds",
                            "prompt_tokens": "Prompt tokens",
                            "completion_tokens": "Completion tokens",
                            "total_tokens": "Total tokens",
                        }
                    )
                    st.dataframe(timing_display, width="stretch", hide_index=True)

    # ---- 5. Downloads: pre-registration and plain-language report
    st.divider()
    st.header("Downloads")
    st.caption(
        "Take the plan and the results with you: the pre-registration to share "
        "before the test, and the plain-language report to share after it."
    )
    prereg = preregistration_markdown(
        intake_context,
        {
            "design": recommendation.design,
            "title": recommendation.title,
            "why": recommendation.why,
            "do": list(recommendation.do),
            "check": recommendation.check,
        },
        list(designs),
        best_block_days=rec_block_days,
    )
    st.download_button(
        "⬇ Download pre-registration — design, end date and analysis plan to share with your team",
        data=prereg,
        file_name="pre-registration.md",
        mime="text/markdown",
        width="content",
    )

    # ---- plain-language report download (English or Spanish)
    st.markdown("**Plain-language report**")
    report_language = st.radio(
        "Report language / Idioma del informe",
        options=["English", "Español"],
        horizontal=True,
        key="report_language",
    )
    report_lang = "es" if report_language == "Español" else "en"
    report_text = plain_report_markdown(
        intake_context,
        {
            "design": recommendation.design,
            "title": recommendation.title,
            "why": recommendation.why,
            "do": list(recommendation.do),
            "check": recommendation.check,
            "remaining_risks": list(recommendation.remaining_risks),
        },
        crash,
        guards,
        list(designs),
        best_block_days=rec_block_days,
        lang=report_lang,
    )
    st.download_button(
        "⬇ Download plain-language report — share the results with your team",
        data=report_text,
        file_name=(
            "informe-del-experimento.md"
            if report_lang == "es"
            else "experiment-report.md"
        ),
        mime="text/markdown",
        width="content",
        key="download_plain_report",
    )


if __name__ == "__main__":
    main()
