"""Streamlit skeleton for the Experiment Flight Simulator.

Runs against the Day 1 stub, so every number shown is synthetic. The layout is
the real one: controls in the sidebar, heatmap and results table in the main
pane, recommendation and routing log below.
"""

import pandas as pd
import streamlit as st

from experiment_flight_sim import DESIGNS, FAILURES, RoutingLog, run_simulation

DEFAULT_SPEC = {
    "n_users": 50_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8,
    "true_effect": 0.03,
    "split": 0.5,
    "spillover_leak": 0.30,
    "srm_loss": 0.05,
    "peek_daily": 28,
    "novelty_mult": 3.0,
    "novelty_half_life": 5.0,
    "carryover": 0.50,
}
DEFAULT_DESIGNS = ["user_level", "switchback"]
DEFAULT_FAILURES = ["none", "spillover", "srm", "peeking"]
DEFAULT_RUNS = 500
DEFAULT_SEED = 42

DESIGN_LABELS = {
    "user_level": "User-level",
    "switchback": "Switchback",
    "geo": "Geo / cluster",
    "cuped": "CUPED",
}
FAILURE_LABELS = {
    "none": "No failure",
    "spillover": "Spillover",
    "srm": "Sample ratio mismatch",
    "peeking": "Peeking",
    "novelty": "Novelty decay",
    "carryover": "Carryover",
}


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


def _recommendation(results: pd.DataFrame) -> str:
    """Stub recommendation: best design by mean absolute bias, then FPR."""
    summary = (
        results.groupby("design", as_index=False)
        .agg(mean_abs_bias=("bias_pct", lambda s: s.abs().mean()),
             mean_fpr=("false_positive_rate", "mean"))
        .sort_values(["mean_abs_bias", "mean_fpr"])
    )
    best = summary.iloc[0]
    label = DESIGN_LABELS.get(best["design"], best["design"])
    return (
        f"**{label}** has the smallest average bias across the selected failure "
        f"modes ({best['mean_abs_bias']:.1f}% of the true effect). "
        "Stub engine — rerun once the real engine lands before trusting this."
    )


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

with st.sidebar:
    st.header("Experiment")
    with st.form("controls"):
        n_users = st.number_input("Users", min_value=1_000, max_value=10_000_000,
                                  value=DEFAULT_SPEC["n_users"], step=1_000)
        n_regions = st.number_input("Regions", min_value=2, max_value=200,
                                    value=DEFAULT_SPEC["n_regions"], step=1)
        days = st.number_input("Duration (days)", min_value=1, max_value=90,
                               value=DEFAULT_SPEC["days"], step=1)
        baseline = st.number_input("Baseline orders / user / week", min_value=0.01,
                                   max_value=10.0, value=DEFAULT_SPEC["baseline"],
                                   step=0.05, format="%.2f")
        true_effect_pct = st.number_input("True effect (%)", min_value=-50.0,
                                          max_value=50.0,
                                          value=DEFAULT_SPEC["true_effect"] * 100,
                                          step=0.5)
        split = st.slider("Treatment split", min_value=0.1, max_value=0.9,
                          value=DEFAULT_SPEC["split"], step=0.05)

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
                                       DEFAULT_SPEC["spillover_leak"], 0.05)
            srm_loss = st.slider("SRM missing share", 0.0, 0.5,
                                 DEFAULT_SPEC["srm_loss"], 0.01)
            peek_daily = st.number_input("Peeking looks", min_value=1, max_value=90,
                                         value=DEFAULT_SPEC["peek_daily"], step=1)
            novelty_mult = st.slider("Novelty multiplier", 1.0, 5.0,
                                     DEFAULT_SPEC["novelty_mult"], 0.5)
            novelty_half_life = st.slider("Novelty half-life (days)", 1.0, 30.0,
                                          DEFAULT_SPEC["novelty_half_life"], 1.0)
            carryover = st.slider("Carryover share", 0.0, 1.0,
                                  DEFAULT_SPEC["carryover"], 0.05)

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

if "spec" not in st.session_state:
    st.session_state["spec"] = DEFAULT_SPEC
    st.session_state["designs"] = tuple(DEFAULT_DESIGNS)
    st.session_state["failures"] = tuple(DEFAULT_FAILURES)
    st.session_state["n_runs"] = DEFAULT_RUNS
    st.session_state["seed"] = DEFAULT_SEED

spec = st.session_state["spec"]
designs = st.session_state["designs"]
failures = st.session_state["failures"]
n_runs = st.session_state["n_runs"]
seed = st.session_state["seed"]

routing_log = RoutingLog()
with st.spinner("Running simulations…"):
    with routing_log.step("Simulate", model="local Python"):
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
st.success(_recommendation(results))

st.subheader("Routing log")
with st.expander("Agent steps", expanded=False):
    log_display = routing_log.to_dataframe().rename(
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
    totals = routing_log.totals()
    st.caption(
        f"{totals['steps']} step(s) · {totals['seconds']:.2f}s · "
        f"{totals['total_tokens']:,} tokens"
    )
    st.caption("Parse, Plan, and Recommend populate once the agent layer lands.")
