"""Streamlit app for the Experiment Flight Simulator.

Two stages:

1. **Intake** — a full-width chat interviews the user and fills the spec.
   Confirming the setup starts the simulation and moves to stage 2.
2. **Results** — the chat docks as a read-only transcript beside the
   dashboard (metrics, heatmap, results, recommendation, routing log).
   "Edit setup" returns to intake with the chat intact; "New experiment"
   starts a fresh intake.

The API key is app-hosted: ``FIREWORKS_API_KEY`` comes from Streamlit secrets
in a deployment, falling back to the environment or ``.env`` for local dev.
"""

import os

import pandas as pd
import streamlit as st

from experiment_flight_sim import (
    DESIGNS,
    GRID_FAILURES,
    RoutingLog,
    run_simulation,
)
from experiment_flight_sim.intake import (
    PERIOD_LABELS,
    IntakeSession,
    describe_baseline,
    fallback_question,
    intake_turn,
    to_simulation_spec,
    unit_to_designs,
)
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.recommend import DESIGN_LABELS, FAILURE_LABELS, recommend
from experiment_flight_sim.sweeps import (
    FAILURE_SWEEPS,
    break_even,
    sweep_cells,
    sweep_summary,
)

# Runs per cell. 200 keeps Monte Carlo noise ~±1.5 points on rates while the
# full grid finishes in seconds; overridable so UI tests run the real engine
# cheaply.
DEFAULT_RUNS = int(os.environ.get("EFS_APP_RUNS", "200"))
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


@st.cache_data(show_spinner=False)
def _run_sweeps(spec: dict, designs: tuple[str, ...], failures: tuple[str, ...],
                n_runs: int, seed: int) -> pd.DataFrame:
    return sweep_cells(spec, list(designs), list(failures), n_runs=n_runs, seed=seed)


def _intensity_label(failure: str, value: float) -> str:
    """Human-readable intensity: percents for leaks/carryover, count for looks."""
    if failure == "peeking":
        return f"{int(value)} looks"
    return f"{value * 100:g}%"


def _break_text(failure: str, result: dict) -> str:
    if result["threshold"] is None:
        return "does not break across the swept range"
    reasons = ", ".join(result["reasons"])
    return f"breaks at {_intensity_label(failure, result['threshold'])} ({reasons})"


def _heatmap(results: pd.DataFrame, value_col: str, fmt: str, by_magnitude: bool):
    """Pivot to designs × failures and color by value (or magnitude)."""
    pivot = results.pivot(index="design", columns="failure", values=value_col)
    pivot = pivot.reindex(index=[d for d in DESIGNS if d in pivot.index])
    pivot = pivot.reindex(columns=[f for f in GRID_FAILURES if f in pivot.columns])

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
        "recommendation",
        "recommend_log",
        "intake_context",
    ):
        st.session_state.pop(key, None)
    st.session_state["stage"] = "intake"


def main() -> None:
    st.set_page_config(
        page_title="Experiment Flight Simulator",
        page_icon="✈️",
        layout="wide",
    )

    st.title("Experiment Flight Simulator")
    st.caption(
        "Crash-test an A/B test design against simulated failure scenarios. "
        "Designs without a plug-in yet (geo, CUPED) still show placeholder numbers."
    )

    st.session_state.setdefault("stage", "intake")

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

    # ---------------------------------------------------------------- stage 1: intake
    if st.session_state["stage"] == "intake":
        intake = st.session_state["intake"]
        intake_log = st.session_state["intake_log"]

        st.subheader("Experiment intake")
        for message in st.session_state["chat"]:
            with st.chat_message(message["role"]):
                st.write(message["content"])

        for conflict in intake.conflicts:
            st.warning(
                f"Unresolved discrepancy on **{conflict['field']}**: earlier "
                f"“{conflict['previous']}”, now “{conflict['new']}”."
            )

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

        if intake.complete() and not intake.conflicts:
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
                units = ["user", "account", "region", "window"]
                experiment_unit = st.selectbox(
                    "Randomization unit",
                    options=units,
                    index=units.index(values.get("experiment_unit") or "user"),
                )
                col1, col2, col3 = st.columns(3)
                n_units = col1.number_input(
                    "Units in the test", min_value=1, max_value=100_000_000,
                    value=int(values["n_units"]), step=1_000,
                )
                n_clusters = col2.number_input(
                    "Clusters / regions", min_value=1, max_value=100_000,
                    value=int(values["n_clusters"]), step=1,
                )
                units_per_cluster = col3.number_input(
                    "Units per cluster", min_value=1, max_value=1_000_000,
                    value=int(values["units_per_cluster"]), step=100,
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
                    confirmed = {
                        "business_type": business_type.strip(),
                        "change": str(values["change"]),
                        "metric": metric.strip(),
                        "metric_unit": metric_unit.strip(),
                        "metric_type": metric_type,
                        "baseline": float(baseline),
                        "baseline_period": baseline_period,
                        "minimum_effect_pct": float(effect),
                        "experiment_unit": experiment_unit,
                        "n_units": int(n_units),
                        "n_clusters": int(n_clusters),
                        "units_per_cluster": int(units_per_cluster),
                        "duration_days": int(days),
                    }
                    st.session_state["spec"] = to_simulation_spec(confirmed)
                    st.session_state["intake_context"] = confirmed
                    st.session_state["designs"] = tuple(
                        unit_to_designs(experiment_unit)
                    )
                    st.session_state["preferred_design"] = unit_to_designs(
                        experiment_unit
                    )[0]
                    st.session_state["failures"] = tuple(GRID_FAILURES)
                    st.session_state.pop("recommendation", None)
                    st.session_state["chat"].append(
                        {"role": "assistant", "content": "Confirmed — running the simulation."}
                    )
                    st.session_state["stage"] = "results"
                    st.rerun()

        st.stop()

    # ---------------------------------------------------------------- stage 2: results
    chat_col, main_col = st.columns([1, 2.2], gap="large")

    with chat_col:
        st.subheader("Experiment intake")
        st.caption("Read-only transcript")
        for message in st.session_state["chat"]:
            with st.chat_message(message["role"]):
                st.write(message["content"])

        if st.button("Edit setup", width="stretch"):
            st.session_state["stage"] = "intake"
            st.session_state.pop("recommendation", None)
            st.rerun()
        if st.button("New experiment", width="stretch"):
            _reset_experiment()
            st.rerun()

    with main_col:
        spec = st.session_state["spec"]
        designs = st.session_state["designs"]
        failures = st.session_state["failures"]

        run_log = RoutingLog()
        with st.spinner("Running simulations…"):
            with run_log.step("Simulate", model="local Python"):
                results = _run(spec, designs, failures, DEFAULT_RUNS, DEFAULT_SEED)
            with run_log.step("Sweep", model="local Python"):
                sweeps = _run_sweeps(spec, designs, failures, DEFAULT_RUNS, DEFAULT_SEED)

        cells = len(designs) * len(failures)
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Cells", cells)
        col2.metric("Simulated experiments", f"{cells * DEFAULT_RUNS:,}")
        col3.metric("True effect", f"{spec['true_effect'] * 100:.1f}%")
        col4.metric("Runs per cell", f"{DEFAULT_RUNS:,}")

        intake_context = st.session_state.get("intake_context")
        if intake_context:
            st.caption(
                describe_baseline(
                    float(intake_context["baseline"]),
                    str(intake_context["baseline_period"]),
                    int(intake_context["duration_days"]),
                    str(intake_context["metric_type"]),
                )
            )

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

        if not sweeps.empty:
            st.subheader("Robustness sweeps")
            st.caption(
                "Each failure mode swept over a range of intensities. A design breaks "
                "when bias reaches 5% of the true effect, or the false-positive rate / "
                "coverage leave the Monte Carlo-aware band around 5% / 95% (the band "
                "widens at fewer runs). Break-even is the lowest intensity from which "
                "every higher intensity also fails."
            )
            for failure, (param, values) in FAILURE_SWEEPS.items():
                group = sweeps[sweeps["failure"] == failure]
                if group.empty:
                    continue
                labels = ", ".join(_intensity_label(failure, float(v)) for v in values)
                st.markdown(f"**{FAILURE_LABELS.get(failure, failure)}** — `{param}`: {labels}")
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
                st.dataframe(table, width="stretch", hide_index=True)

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
                    context=st.session_state.get("intake_context"),
                    sweep_summary=sweep_summary(sweeps) if not sweeps.empty else None,
                )
            st.session_state["recommendation"] = recommendation
            st.session_state["recommend_log"] = recommend_log
        st.success(recommendation.text)
        if recommendation.source == "fallback":
            reason = recommendation.fallback_reason or "model unavailable"
            st.caption(f"Deterministic fallback — {reason}")
        if recommendation.remaining_risks:
            st.caption(
                "Remaining risks: "
                + ", ".join(FAILURE_LABELS.get(r, r) for r in recommendation.remaining_risks)
            )

        st.info(
            "**Guardrail — sample ratio mismatch (SRM).** SRM is not in the grid "
            "because it breaks every design the same way, so it says nothing about "
            "which design to pick. If even 5% of your least-active treated users "
            "silently drop out (for example, the new version crashes on old "
            "phones), the treated group looks better than it is: the estimate is "
            "biased upward by about 160% and every design here would call it a "
            "win. Check the treatment/control split with a chi-square test before "
            "trusting any result."
        )

        st.subheader("Routing log")
        with st.expander("Agent steps", expanded=False):
            intake_log = st.session_state.get("intake_log")
            recommend_log = st.session_state.get("recommend_log")
            logs = [
                log
                for log in (intake_log, run_log, recommend_log)
                if log is not None and len(log)
            ]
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


if __name__ == "__main__":
    main()
