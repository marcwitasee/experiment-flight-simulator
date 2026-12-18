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

from experiment_flight_sim import RoutingLog, run_simulation
from experiment_flight_sim.intake import (
    INTERFERENCE_OPTIONS,
    PERIOD_LABELS,
    TARGET_LEVELS,
    IntakeSession,
    describe_baseline,
    fallback_question,
    intake_turn,
    to_simulation_spec,
)
from experiment_flight_sim.matrix import (
    build_matrix,
    design_label,
    failure_label,
    render_matrix_html,
    render_srm_bar,
    srm_bar_text,
)
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.plan import plan as run_plan
from experiment_flight_sim.recommend import DESIGN_LABELS, FAILURE_LABELS, recommend
from experiment_flight_sim.redteam import (
    attack_writing_timing,
    plain_attack_status,
    plain_summary,
    run_red_team,
)
from experiment_flight_sim.sweeps import (
    FAILURE_SWEEPS,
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
# Plain descriptions for the sweep headings in "See the math" (no raw keys).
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
        "redteam_report",
        "redteam_log",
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
            if conflict.get("source") == "counts":
                st.warning(conflict["question"])
            else:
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
                col1, col2, col3 = st.columns(3)
                n_users = col1.number_input(
                    "Users in the test", min_value=1, max_value=100_000_000,
                    value=int(values["n_users"]), step=1_000,
                )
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
                        "target_level": target_level,
                        "n_users": int(n_users),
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
                        "redteam_report",
                        "redteam_log",
                    ):
                        st.session_state.pop(key, None)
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
            st.session_state.pop("redteam_report", None)
            st.session_state.pop("redteam_log", None)
            st.rerun()
        if st.button("New experiment", width="stretch"):
            _reset_experiment()
            st.rerun()

    with main_col:
        spec = dict(st.session_state["spec"])
        intake_context = st.session_state.get("intake_context") or {}

        plan_result = st.session_state.get("plan")
        if plan_result is None:
            plan_log = RoutingLog()
            with st.spinner("Planning the simulations…"):
                plan_result = run_plan(intake_context, nexus=nexus, log=plan_log)
            st.session_state["plan"] = plan_result
            st.session_state["plan_log"] = plan_log
        plan_log = st.session_state.get("plan_log")
        designs = tuple(plan_result.designs)
        failures = tuple(plan_result.failures)
        preferred_design = plan_result.preferred_design
        plan_notes = list(plan_result.notes)

        if not designs:
            st.subheader("No runnable design")
            for note in plan_notes:
                st.warning(note)
            st.caption(
                "No numbers are shown because this setup has no design the simulator "
                "can run yet."
            )
            st.stop()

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
                    preferred_design=preferred_design,
                    context={
                        **intake_context,
                        "plan_notes": plan_notes,
                        "plan_rationale": plan_result.rationale,
                        "block_sweep": block_sweep_context,
                    },
                    sweep_summary=sweep_summary(sweeps) if not sweeps.empty else None,
                )
            st.session_state["recommendation"] = recommendation
            st.session_state["recommend_log"] = recommend_log

        # Recommendation first, then the SRM guardrail note right under it.
        st.subheader("Recommendation")
        st.success(recommendation.text)
        if recommendation.source == "fallback":
            reason = recommendation.fallback_reason or "model unavailable"
            st.caption(f"Deterministic fallback — {reason}")
        if recommendation.remaining_risks:
            st.caption(
                "Remaining risks: "
                + ", ".join(FAILURE_LABELS.get(r, r) for r in recommendation.remaining_risks)
            )

        if "srm" not in failures:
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

        st.subheader("How each design holds up")
        matrix_failures = tuple(f for f in failures if f != "srm")
        matrix = build_matrix(
            results,
            sweeps,
            designs,
            matrix_failures,
            group_label=str(intake_context.get("group_label") or ""),
        )
        st.markdown(render_matrix_html(matrix), unsafe_allow_html=True)
        if "srm" in failures:
            bar = srm_bar_text(results, designs)
            if bar:
                st.markdown(render_srm_bar(bar), unsafe_allow_html=True)
        st.caption(
            "Red: breaks even at mild or typical levels. Amber: only breaks when the "
            "problem is severe. Green: holds up at every level tested. Grey: couldn't "
            "simulate."
        )

        show_math = bool(
            plan_result.rationale or plan_notes or not sweeps.empty or not block_table.empty
        )
        if show_math:
            with st.expander("See the math", expanded=False):
                if plan_result.source == "fallback":
                    reason = plan_result.fallback_reason or "model unavailable"
                    st.caption(f"Deterministic fallback plan — {reason}")
                if plan_result.rationale:
                    st.markdown("**Why these simulations**")
                    designs_reason = plan_result.rationale.get("designs")
                    if designs_reason:
                        st.caption(f"Designs: {designs_reason}")
                    for failure, reason in (
                        plan_result.rationale.get("failures_included") or {}
                    ).items():
                        st.caption(
                            f"Included {FAILURE_LABELS.get(failure, failure)}: {reason}"
                        )
                    for failure, reason in (
                        plan_result.rationale.get("failures_left_out") or {}
                    ).items():
                        st.caption(
                            f"Left out {FAILURE_LABELS.get(failure, failure)}: {reason}"
                        )
                for note in plan_notes:
                    st.info(note)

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

                if not sweeps.empty:
                    st.markdown("**Failure intensity sweeps**")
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
                        if failure == "peeking":
                            values_text = ", ".join(str(int(v)) for v in values)
                        else:
                            values_text = ", ".join(f"{float(v) * 100:g}%" for v in values)
                        param_label = SWEEP_PARAM_LABELS.get(param, param)
                        st.markdown(
                            f"**{failure_label(failure)}** — {param_label}: {values_text}"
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
                        st.dataframe(table, width="stretch", hide_index=True)

                if not block_table.empty:
                    st.markdown("**Switchback block length**")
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
                    st.dataframe(block_display, width="stretch", hide_index=True)
                    if best_block is not None:
                        st.caption(f"Recommended block length: {best_block} days.")
                    if block_note:
                        st.caption(block_note)

        # ------------------------------------------------------------- red team
        st.subheader("Red team")
        st.caption(
            "A strong model proposes ways the recommended design could fail that "
            "the simulation hasn't covered yet. Fast models write each attack as a "
            "small simulation module; only attacks that pass the automatic checks "
            "and change the results are scored against each design."
        )
        redteam_report = st.session_state.get("redteam_report")
        if st.button("Run red team", width="stretch"):
            redteam_log = RoutingLog()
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
        if redteam_report is not None:
            if redteam_report.status != "ok":
                st.info(f"Red team unavailable: {redteam_report.reason or 'no attacks'}")
            else:
                group_label = str(intake_context.get("group_label") or "")
                rec_label = design_label(
                    str(redteam_report.recommended_design or ""), group_label
                )
                st.markdown(f"**{plain_summary(redteam_report, rec_label)}**")
                baseline = redteam_report.baseline_for(redteam_report.recommended_design)
                overview = pd.DataFrame(
                    [
                        {
                            "Attack": attack.idea.title,
                            "What it tries": attack.idea.mechanism,
                            "Result": plain_attack_status(
                                attack,
                                redteam_report.recommended_design,
                                rec_label,
                                baseline=baseline,
                            ),
                        }
                        for attack in redteam_report.attacks
                    ]
                )
                st.dataframe(overview, width="stretch", hide_index=True)
                if redteam_report.skipped_designs:
                    st.caption(
                        "Not simulated yet, so not scored: "
                        + ", ".join(
                            design_label(d, group_label)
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
                        a for a in redteam_report.attacks if a.status == "rejected"
                    ]
                    if rejected:
                        st.markdown("**Rejected attacks (error detail)**")
                        st.dataframe(
                            pd.DataFrame(
                                [
                                    {
                                        "Attack": attack.idea.title,
                                        "Attempts": attack.attempts,
                                        "Reason": attack.error or "validation failed",
                                    }
                                    for attack in rejected
                                ]
                            ),
                            width="stretch",
                            hide_index=True,
                        )
                    timing = attack_writing_timing(st.session_state.get("redteam_log"))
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

        st.subheader("Routing log")
        with st.expander("Agent steps", expanded=False):
            intake_log = st.session_state.get("intake_log")
            recommend_log = st.session_state.get("recommend_log")
            redteam_log = st.session_state.get("redteam_log")
            logs = [
                log
                for log in (intake_log, plan_log, run_log, recommend_log, redteam_log)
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
