"""Streamlit app for the Experiment Flight Simulator.

With a Fireworks key, the app interviews the user in chat to fill the spec
(agent Parse step); without one it falls back to the manual sidebar form.
Both paths feed the same dashboard, which runs against the stub engine.
"""

import pandas as pd
import streamlit as st

from experiment_flight_sim import DESIGNS, FAILURES, RoutingLog, run_simulation
from experiment_flight_sim.intake import (
    SIMULATION_DEFAULTS,
    IntakeSession,
    parse_turn,
    risks_to_failures,
    to_simulation_spec,
    unit_to_designs,
)
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.recommend import DESIGN_LABELS, FAILURE_LABELS, recommend

DEFAULT_DESIGNS = ["user_level", "switchback"]
DEFAULT_FAILURES = ["none", "spillover", "srm", "peeking"]
DEFAULT_RUNS = 500
DEFAULT_SEED = 42

INTRO = (
    "Hi! Tell me about the experiment you're thinking of running — what change "
    "are you considering, and on what metric? I'll ask a few follow-ups, then "
    "crash-test designs against simulated failure modes."
)


@st.cache_data(show_spinner=False)
def _run(spec: dict, designs: tuple[str, ...], failures: tuple[str, ...],
         n_runs: int, seed: int) -> pd.DataFrame:
    return run_simulation(spec, list(designs), list(failures), n_runs=n_runs, seed=seed)


def _heatmap(results: pd.DataFrame, value_col: str, fmt: str, by_magnitude: bool):
    """Pivot to designs × failures and color by value (or magnitude)."""
    pivot = results.pivot(index="design", columns="failure", values=value_col)
    pivot = pivot.reindex(index=[d for d in DESIGNS if d in pivot.index])
    pivot = pivot.reindex(columns=[f for f in FAILURES if f in pivot.columns])

    values = pivot.to_numpy(dtype=float)
    scored = abs(values) if by_magnitude else values
    lo, hi = scored.min(), scored.max()
    span = (hi - lo) or 1.0

    def _cell(value: float) -> str:
        scaled = abs(value) if by_magnitude else value
        t = (scaled - lo) / span
        red = int(220 - 150 * t)
        green = int(70 + 130 * t)
        return f"background-color: rgba({red},{green},90,0.55); color: #111"

    styled = pivot.style.map(_cell).format(fmt)
    styled = styled.set_caption(value_col).set_table_styles(
        [{"selector": "th", "props": [("text-align", "left")]}]
    )
    return styled


st.set_page_config(
    page_title="Experiment Flight Simulator",
    page_icon="✈️",
    layout="wide",
)

st.title("Experiment Flight Simulator")
st.caption(
    "Crash-test an A/B test design against simulated failure scenarios. "
    "**Stub engine — every number below is synthetic.**"
)

# ---------------------------------------------------------------- intake chat
nexus = NexusClient.from_env()

if nexus is None:
    st.info(
        "**Chat intake is off** — set `FIREWORKS_API_KEY` (environment variable "
        "or a `.env` file) to let the agent interview you. The manual controls "
        "in the sidebar work either way."
    )
else:
    if "chat" not in st.session_state:
        st.session_state["chat"] = [{"role": "assistant", "content": INTRO}]
        st.session_state["intake"] = IntakeSession()
        st.session_state["intake_log"] = RoutingLog()

    intake = st.session_state["intake"]
    intake_log = st.session_state["intake_log"]

    st.subheader("Experiment intake")
    for message in st.session_state["chat"]:
        with st.chat_message(message["role"]):
            st.write(message["content"])

    if intake.extracted or intake.pending():
        filled = ", ".join(f"`{name}`" for name in intake.extracted) or "nothing yet"
        line = f"**Extracted:** {filled}"
        if intake.pending():
            line += f" · missing: {', '.join(intake.pending())}"
        if intake.declined:
            line += f" · will default: {', '.join(intake.declined)}"
        st.markdown(line)

    prompt = st.chat_input("Describe the experiment you want to run…")
    if prompt:
        st.session_state["chat"].append({"role": "user", "content": prompt})
        try:
            before_declined = set(intake.declined)
            payload = parse_turn(nexus, st.session_state["chat"], log=intake_log)
            intake.update(payload)
            newly_declined = [d for d in intake.declined if d not in before_declined]
            prefix = (
                f"Got it — I'll use defaults for: {', '.join(newly_declined)}. "
                if newly_declined
                else ""
            )
            if intake.complete():
                reply = prefix + "I have everything I need — confirm the setup below."
            else:
                question = intake.ask_next()
                reply = prefix + (question or "Confirm the setup below.")
        except ValueError:
            reply = (
                "I couldn't turn that into settings — could you rephrase, with "
                "the numbers spelled out?"
            )
        except Exception as exc:  # noqa: BLE001 - show the user, don't crash the app
            reply = f"The model call failed ({exc}). Try again, or use the sidebar."
        st.session_state["chat"].append({"role": "assistant", "content": reply})
        st.rerun()

    if intake.can_confirm():
        values = intake.values()
        defaulted = intake.defaults_used()
        with st.form("confirm_intake"):
            st.markdown("**Confirm the setup**")
            if defaulted:
                st.caption(f"Using defaults for: {', '.join(defaulted)} — edit below.")
            col1, col2 = st.columns(2)
            baseline = col1.number_input(
                "Baseline (metric value today)", min_value=0.01, max_value=1_000.0,
                value=float(values["baseline"]), step=0.05, format="%.2f",
            )
            effect = col2.number_input(
                "Smallest lift worth detecting (%)", min_value=0.1, max_value=50.0,
                value=abs(float(values["minimum_effect_pct"])), step=0.5,
            )
            traffic = col1.number_input(
                "Users in the test", min_value=100, max_value=10_000_000,
                value=int(values["traffic_users"]), step=1_000,
            )
            days = col2.number_input(
                "Duration (days)", min_value=1, max_value=90,
                value=int(values["duration_days"]), step=1,
            )
            unit = st.selectbox(
                "Randomization unit hint",
                options=["user", "region", "window"],
                index=["user", "region", "window"].index(values.get("unit") or "user"),
            )
            risks = st.text_input(
                "Known risks (comma-separated)",
                value=", ".join(intake.extracted.get("known_risks", [])),
            )
            if st.form_submit_button("Run simulation", type="primary"):
                confirmed = {
                    "baseline": float(baseline),
                    "minimum_effect_pct": float(effect),
                    "traffic_users": int(traffic),
                    "duration_days": int(days),
                }
                risk_list = [r.strip() for r in risks.split(",") if r.strip()]
                st.session_state["spec"] = to_simulation_spec(confirmed)
                st.session_state["designs"] = tuple(unit_to_designs(unit))
                st.session_state["preferred_design"] = unit_to_designs(unit)[0]
                st.session_state["failures"] = tuple(
                    risks_to_failures(risk_list or None)
                )
                st.session_state["has_results"] = True
                st.session_state.pop("recommendation", None)
                st.session_state["chat"].append(
                    {"role": "assistant", "content": "Confirmed — results below."}
                )
                st.rerun()

# ---------------------------------------------------------------- manual form
with st.sidebar:
    st.header("Experiment")
    with st.form("controls"):
        n_users = st.number_input("Users", min_value=1_000, max_value=10_000_000,
                                  value=SIMULATION_DEFAULTS["n_users"], step=1_000)
        n_regions = st.number_input("Regions", min_value=2, max_value=200,
                                    value=SIMULATION_DEFAULTS["n_regions"], step=1)
        days = st.number_input("Duration (days)", min_value=1, max_value=90,
                               value=SIMULATION_DEFAULTS["days"], step=1)
        baseline = st.number_input("Baseline orders / user / week", min_value=0.01,
                                   max_value=10.0, value=SIMULATION_DEFAULTS["baseline"],
                                   step=0.05, format="%.2f")
        true_effect_pct = st.number_input("True effect (%)", min_value=-50.0,
                                          max_value=50.0,
                                          value=SIMULATION_DEFAULTS["true_effect"] * 100,
                                          step=0.5)
        split = st.slider("Treatment split", min_value=0.1, max_value=0.9,
                          value=SIMULATION_DEFAULTS["split"], step=0.05)

        st.subheader("Designs")
        designs = st.multiselect(
            "Designs to test", options=list(DESIGNS), default=DEFAULT_DESIGNS,
            format_func=lambda d: DESIGN_LABELS[d],
        )

        st.subheader("Failure modes")
        failures = st.multiselect(
            "Failure modes to test", options=list(FAILURES), default=DEFAULT_FAILURES,
            format_func=lambda f: FAILURE_LABELS[f],
        )

        with st.expander("Failure settings"):
            spillover_leak = st.slider("Spillover leak", 0.0, 1.0,
                                       SIMULATION_DEFAULTS["spillover_leak"], 0.05)
            srm_loss = st.slider("SRM missing share", 0.0, 0.5,
                                 SIMULATION_DEFAULTS["srm_loss"], 0.01)
            peek_daily = st.number_input("Peeking looks", min_value=1, max_value=90,
                                         value=SIMULATION_DEFAULTS["peek_daily"], step=1)
            novelty_mult = st.slider("Novelty multiplier", 1.0, 5.0,
                                     SIMULATION_DEFAULTS["novelty_mult"], 0.5)
            novelty_half_life = st.slider("Novelty half-life (days)", 1.0, 30.0,
                                          SIMULATION_DEFAULTS["novelty_half_life"], 1.0)
            carryover = st.slider("Carryover share", 0.0, 1.0,
                                  SIMULATION_DEFAULTS["carryover"], 0.05)

        st.subheader("Simulation")
        n_runs = st.number_input("Runs per cell", min_value=10, max_value=5_000,
                                 value=DEFAULT_RUNS, step=50)
        seed = st.number_input("Seed", min_value=0, max_value=1_000_000,
                               value=DEFAULT_SEED, step=1)
        submitted = st.form_submit_button("Run simulation", type="primary")

if submitted:
    if not designs or not failures:
        st.error("Pick at least one design and one failure mode.")
        st.stop()
    st.session_state["spec"] = {
        "n_users": int(n_users),
        "n_regions": int(n_regions),
        "days": int(days),
        "baseline": float(baseline),
        "true_effect": float(true_effect_pct) / 100.0,
        "split": float(split),
        "spillover_leak": float(spillover_leak),
        "srm_loss": float(srm_loss),
        "peek_daily": int(peek_daily),
        "novelty_mult": float(novelty_mult),
        "novelty_half_life": float(novelty_half_life),
        "carryover": float(carryover),
    }
    st.session_state["designs"] = tuple(designs)
    st.session_state["failures"] = tuple(failures)
    st.session_state["n_runs"] = int(n_runs)
    st.session_state["seed"] = int(seed)
    st.session_state["preferred_design"] = None
    st.session_state["has_results"] = True
    st.session_state.pop("recommendation", None)

st.session_state.setdefault("n_runs", DEFAULT_RUNS)
st.session_state.setdefault("seed", DEFAULT_SEED)

# ---------------------------------------------------------------- dashboard
if not st.session_state.get("has_results"):
    st.subheader("Get started")
    if nexus is None:
        st.info(
            "Set the experiment in the sidebar, then press **Run simulation** "
            "to crash-test designs."
        )
    else:
        st.info(
            "Describe your experiment in the chat above, or set it in the "
            "sidebar and press **Run simulation**."
        )
    st.stop()

spec = st.session_state["spec"]
designs = st.session_state["designs"]
failures = st.session_state["failures"]
n_runs = st.session_state["n_runs"]
seed = st.session_state["seed"]

run_log = RoutingLog()
with st.spinner("Running simulations…"):
    with run_log.step("Simulate", model="local Python"):
        results = _run(spec, designs, failures, n_runs, seed)

cells = len(designs) * len(failures)
col1, col2, col3, col4 = st.columns(4)
col1.metric("Cells", cells)
col2.metric("Simulated experiments", f"{cells * n_runs:,}")
col3.metric("True effect", f"{spec['true_effect'] * 100:.1f}%")
col4.metric("Runs per cell", f"{n_runs:,}")

st.subheader("Crash-test heatmap")
view = st.radio(
    "Show",
    options=["Bias (% of true effect)", "False-positive rate"],
    horizontal=True,
)
if view == "Bias (% of true effect)":
    st.dataframe(
        _heatmap(results, "bias_pct", "{:.1f}%", by_magnitude=True),
        width="stretch",
    )
    st.caption("Darker red means the design is further from the true effect.")
else:
    st.dataframe(
        _heatmap(results, "false_positive_rate", "{:.3f}", by_magnitude=False),
        width="stretch",
    )
    st.caption("Darker red means a higher false-positive rate; 0.05 is the target.")

st.subheader("Results")
display = results.copy()
display["design"] = display["design"].map(DESIGN_LABELS)
display["failure"] = display["failure"].map(FAILURE_LABELS)
st.dataframe(display, width="stretch", hide_index=True)

st.subheader("Recommendation")
recommendation = st.session_state.get("recommendation")
if recommendation is None:
    recommend_log = RoutingLog()
    with st.spinner("Writing recommendation…"):
        recommendation = recommend(
            spec,
            list(designs),
            list(failures),
            results,
            nexus=nexus,
            log=recommend_log,
            preferred_design=st.session_state.get("preferred_design"),
        )
    st.session_state["recommendation"] = recommendation
    st.session_state["recommend_log"] = recommend_log
st.success(recommendation.text)
if recommendation.remaining_risks:
    st.caption(
        "Remaining risks: "
        + ", ".join(FAILURE_LABELS.get(r, r) for r in recommendation.remaining_risks)
    )

st.subheader("Routing log")
with st.expander("Agent steps", expanded=False):
    intake_log = st.session_state.get("intake_log")
    recommend_log = st.session_state.get("recommend_log")
    frames = [
        log.to_dataframe()
        for log in (intake_log, run_log, recommend_log)
        if log is not None and len(log)
    ]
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
    total_steps = len(log_df)
    total_seconds = log_df["seconds"].sum() if len(log_df) else 0.0
    total_tokens = (
        int(log_df["total_tokens"].fillna(0).sum())
        if "total_tokens" in log_df
        else 0
    )
    st.caption(f"{total_steps} step(s) · {total_seconds:.2f}s · {total_tokens:,} tokens")
    st.caption("Plan populates once the agent layer grows.")
