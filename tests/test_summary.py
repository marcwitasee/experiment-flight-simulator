"""Plain-language crash test (summary.py) — hand-made tables, no simulation."""

import numpy as np
import pandas as pd
import pytest

from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.summary import (
    ICONS,
    PROBLEMS,
    SUMMARY_COLUMNS,
    crash_test_summary,
    guardrails,
)

N_RUNS = 200  # limits: fpr <= 0.081, coverage >= 0.919, |bias| < 5

JARGON = ("bias", "fpr", "coverage", "p-value")


def grid_row(design, failure, power=0.92, note="", bias_pct=0.0, fpr=0.05, cov=0.95):
    return {
        "design": design,
        "failure": failure,
        "n_runs": N_RUNS,
        "true_effect": 0.03,
        "mean_estimate": 0.03,
        "bias_pct": bias_pct,
        "false_positive_rate": fpr,
        "power": power,
        "ci_coverage": cov,
        "runtime_s": 0.1,
        "note": note,
    }


def sweep_row(design, failure, intensity, bias_pct=0.0, fpr=0.05, cov=0.95, note=""):
    return {
        "design": design,
        "failure": failure,
        "param": "knob",
        "intensity": float(intensity),
        "bias_pct": bias_pct,
        "false_positive_rate": fpr,
        "power": 0.9,
        "ci_coverage": cov,
        "breaks": False,
        "reasons": [],
        "note": note,
    }


def make_grid(*rows):
    return pd.DataFrame([grid_row(*r) if isinstance(r, tuple) else r for r in rows])


def make_sweeps(*rows):
    return pd.DataFrame([sweep_row(*r) if isinstance(r, tuple) else r for r in rows])


def cell_of(table, design, problem):
    picked = table[(table["design"] == design) & (table["problem"] == problem)]
    assert len(picked) == 1
    return picked.iloc[0]


# ------------------------------------------------------------------ shape

def test_one_row_per_design_and_problem():
    grid = make_grid(("user_level", "none"), ("switchback", "none"))
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.3), ("user_level", "carryover", 0.5),
        ("switchback", "spillover", 0.3), ("switchback", "carryover", 0.5),
    )
    table = crash_test_summary(grid, sweeps, N_RUNS)
    assert list(table.columns) == list(SUMMARY_COLUMNS)
    assert len(table) == 6
    for design in ("user_level", "switchback"):
        assert table[table["design"] == design]["problem"].tolist() == list(PROBLEMS)
    assert "peeking" not in set(table["problem"])  # guardrail, not a cell


# ------------------------------------------------------------------ "none"

def test_none_works_with_power_sentence():
    grid = make_grid(("user_level", "none", 0.92))
    table = crash_test_summary(grid, make_sweeps(), N_RUNS)
    row = cell_of(table, "user_level", "none")
    assert row["verdict"] == "works"
    assert row["icon"] == "✅"
    assert row["detail"] == "catches a real effect of your size 92 times out of 100"
    assert row["fix"] == ""


def test_power_0_3_is_underpowered():
    grid = make_grid(("user_level", "none", 0.3))
    table = crash_test_summary(grid, make_sweeps(), N_RUNS)
    row = cell_of(table, "user_level", "none")
    assert row["verdict"] == "underpowered"
    assert row["icon"] == "⚠️"
    assert row["detail"] == "too small to detect reliably"
    assert "CUPED" in row["fix"]


# ------------------------------------------------------------- sweep verdicts

def test_never_breaks():
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05), ("user_level", "spillover", 0.5),
    )
    table = crash_test_summary(make_grid(("user_level", "none")), sweeps, N_RUNS)
    row = cell_of(table, "user_level", "spillover")
    assert row["verdict"] == "never_breaks"
    assert row["icon"] == "✅"
    assert row["headline"] == "Never breaks"
    assert "up to 50%" in row["detail"]
    assert row["fix"] == "" and pd.isna(row["breaks_at"])


def test_breaks_at_smallest():
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05, -30.0), ("user_level", "spillover", 0.5, -60.0),
    )
    table = crash_test_summary(make_grid(("user_level", "none")), sweeps, N_RUNS)
    row = cell_of(table, "user_level", "spillover")
    assert row["verdict"] == "breaks_at_smallest"
    assert row["icon"] == "❌"
    assert row["breaks_at"] == pytest.approx(0.05)
    assert row["headline"] == "Breaks at the smallest amount"
    assert row["detail"] == "even 5% leaking makes it misleading"
    assert row["fix"] == "take turns by region (switchback) or split whole regions (geo)"


def test_breaks_past_uses_break_even_intensity():
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05),
        ("user_level", "spillover", 0.1, -30.0),
        ("user_level", "spillover", 0.5, -60.0),
    )
    table = crash_test_summary(make_grid(("user_level", "none")), sweeps, N_RUNS)
    row = cell_of(table, "user_level", "spillover")
    assert row["verdict"] == "breaks_past"
    assert row["icon"] == "⚠️"
    assert row["breaks_at"] == pytest.approx(0.1)
    assert row["headline"] == "Breaks past 10%"
    assert row["detail"] == "10% leaking or more makes it misleading"


def test_isolated_broken_row_falls_back_to_lowest_broken_point():
    # Only the top intensity breaks: no stable break-even, but still a break.
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05),
        ("user_level", "spillover", 0.1),
        ("user_level", "spillover", 0.5, -60.0),
    )
    table = crash_test_summary(make_grid(("user_level", "none")), sweeps, N_RUNS)
    row = cell_of(table, "user_level", "spillover")
    assert row["verdict"] == "breaks_past"
    assert row["breaks_at"] == pytest.approx(0.5)


def test_cant_run_from_note_row():
    note = "switchback needs at least 2 regions or groups to switch between"
    sweeps = make_sweeps(
        sweep_row("switchback", "spillover", 0.3, note=note),
        sweep_row("switchback", "carryover", 0.5, note=note),
    )
    grid = make_grid(grid_row("switchback", "none", note=note))
    table = crash_test_summary(grid, sweeps, N_RUNS)
    for problem in PROBLEMS:
        row = cell_of(table, "switchback", problem)
        assert row["verdict"] == "cant_run"
        assert row["icon"] == "❌"
        assert row["detail"] == note


def test_carryover_on_switchback_uses_best_block_days():
    sweeps = make_sweeps(
        ("switchback", "carryover", 0.25, -34.0, 0.05, 0.48),
        ("switchback", "carryover", 0.5, -60.0, 0.05, 0.06),
    )
    table = crash_test_summary(
        make_grid(("switchback", "none")), sweeps, N_RUNS, best_block_days=7
    )
    row = cell_of(table, "switchback", "carryover")
    assert row["verdict"] == "breaks_at_smallest"
    assert row["headline"] == "Breaks with short turns"
    assert row["detail"] == "shorter turns than 7 days give a misleading answer"
    assert row["fix"] == "switch every 7 days and skip the first day of each turn"


def block_sweep_table(*rows):
    return pd.DataFrame(
        [
            {
                "block_days": days,
                "bias_pct": bias,
                "power": 0.9,
                "ci_coverage": 0.95,
                "false_positive_rate": 0.05,
            }
            for days, bias in rows
        ]
    )


def test_block_sweep_negative_bias_beyond_limit_needs_long_turns():
    block_sweep = block_sweep_table((1, -34.0), (2, -20.0), (3, -17.0), (7, -6.0))
    table = crash_test_summary(
        make_grid(("switchback", "none")),
        make_sweeps(),
        N_RUNS,
        block_sweep=block_sweep,
    )
    row = cell_of(table, "switchback", "carryover")
    assert row["verdict"] == "needs_turns"
    assert row["icon"] == "⚠️"
    assert row["headline"] == "Needs 7-day turns"
    assert row["detail"] == "even with 7-day turns it shows about 94% of the real effect"
    assert row["fix"] == (
        "switch every 7 days and skip the first day of each turn (not simulated yet)"
    )


def test_block_sweep_negative_bias_within_limit_works_with_turns():
    block_sweep = block_sweep_table((1, -34.0), (2, -20.0), (3, -17.0), (7, -2.0))
    table = crash_test_summary(
        make_grid(("switchback", "none")),
        make_sweeps(),
        N_RUNS,
        block_sweep=block_sweep,
    )
    row = cell_of(table, "switchback", "carryover")
    assert row["verdict"] == "works"
    assert row["icon"] == "✅"
    assert row["headline"] == "Works with 7-day turns"
    assert row["detail"] == "switch every 7 days; shorter turns give a misleading answer"
    assert row["fix"] == ""


def test_block_sweep_uses_the_shortest_good_turn_length():
    # 2-day turns are already within the limit, so 2 (not 7) is the recommendation.
    block_sweep = block_sweep_table((1, -30.0), (2, -3.0), (7, -1.0))
    table = crash_test_summary(
        make_grid(("switchback", "none")),
        make_sweeps(),
        N_RUNS,
        block_sweep=block_sweep,
    )
    row = cell_of(table, "switchback", "carryover")
    assert row["verdict"] == "works"
    assert row["headline"] == "Works with 2-day turns"


def test_block_sweep_only_affects_switchback_carryover_row():
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05),
        ("switchback", "spillover", 0.05),
        ("user_level", "carryover", 0.5, 0.0, 0.04, 0.95),
    )
    block_sweep = block_sweep_table((1, -34.0), (7, -2.0))
    table = crash_test_summary(
        make_grid(("user_level", "none"), ("switchback", "none")),
        sweeps,
        N_RUNS,
        block_sweep=block_sweep,
    )
    # user_level x carryover still comes from the failure sweep, not block_sweep.
    assert cell_of(table, "user_level", "carryover")["verdict"] == "never_breaks"
    assert cell_of(table, "switchback", "carryover")["verdict"] == "works"


def test_break_rule_follows_pass_limits_n_runs():
    """FPR 0.075 is noise at 200 runs but a break at 500."""
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05, 0.0, 0.075, 0.95),
        ("user_level", "spillover", 0.5, 0.0, 0.075, 0.95),
    )
    grid = make_grid(("user_level", "none"))
    assert cell_of(crash_test_summary(grid, sweeps, 200), "user_level", "spillover")[
        "verdict"
    ] == "never_breaks"
    assert cell_of(crash_test_summary(grid, sweeps, 500), "user_level", "spillover")[
        "verdict"
    ] == "breaks_at_smallest"


def test_noisy_low_power_bias_is_not_flagged_in_summary():
    """geo-like row: +17% bias with a large sd at 200 runs is noise, not a break."""
    sweeps = make_sweeps(
        {
            "design": "geo", "failure": "spillover", "param": "spillover_leak",
            "intensity": 0.3, "bias_pct": 17.0, "false_positive_rate": 0.055,
            "power": 0.05, "ci_coverage": 0.945, "sd_estimate": 0.07,
            "true_effect": 0.03, "breaks": False, "reasons": [], "note": "",
        }
    )
    table = crash_test_summary(make_grid(("geo", "none", 0.05)), sweeps, N_RUNS)
    assert cell_of(table, "geo", "spillover")["verdict"] == "never_breaks"
    assert cell_of(table, "geo", "none")["verdict"] == "underpowered"


# ------------------------------------------------------------------ wording

def test_no_jargon_in_headline_or_detail():
    grid = make_grid(
        ("user_level", "none", 0.3),
        ("geo", "none", 0.9),
        grid_row("switchback", "none", note="switchback needs at least 2 regions"),
    )
    sweeps = make_sweeps(
        ("user_level", "spillover", 0.05),
        ("user_level", "spillover", 0.1, -30.0),
        ("user_level", "carryover", 0.75, 0.0, 0.08, 0.95),
        ("switchback", "spillover", 0.05, -30.0),
        ("switchback", "carryover", 0.25, -34.0, 0.05, 0.48),
        ("switchback", "carryover", 0.5, -60.0, 0.05, 0.06),
    )
    table = crash_test_summary(grid, sweeps, N_RUNS, best_block_days=7)
    produced_verdicts = set(table["verdict"])
    assert produced_verdicts == {
        "works", "underpowered", "never_breaks", "breaks_past",
        "breaks_at_smallest", "cant_run",
    }
    assert set(table["icon"]) <= set(ICONS.values())
    for _, row in table.iterrows():
        text = f"{row['headline']} {row['detail']}".lower()
        for word in JARGON:
            assert word not in text, (row["design"], row["problem"], text)


# ------------------------------------------------------------------ guardrails

def test_guardrails_peeking_uses_user_frequency():
    sweeps = make_sweeps(
        ("user_level", "peeking", 7, 1.9, 0.145, 0.945),
        ("switchback", "peeking", 7, -1.3, 0.180, 0.940),
    )
    spec = dict(SIMULATION_DEFAULTS)
    notes = guardrails(spec, sweeps, N_RUNS)
    peeking = next(n for n in notes if n["problem"] == "peeking")
    assert peeking["title"] == "Checking results early"
    # No design given -> user_level's rate: 1 in round(1/0.145) = 1 in 7.
    assert "7 times" in peeking["message"]
    assert "1 in 20" in peeking["message"]
    assert "1 in 7" in peeking["message"]
    assert peeking["fixes"] == [
        "pick the end date now and don't stop early",
        "if you want to stop early, use a sequential test, e.g. O'Brien-Fleming",
    ]


def test_guardrails_peeking_quotes_the_recommended_design():
    sweeps = make_sweeps(
        ("user_level", "peeking", 7, 1.9, 0.145, 0.945),
        ("switchback", "peeking", 7, -1.3, 0.180, 0.940),
    )
    notes = guardrails(dict(SIMULATION_DEFAULTS), sweeps, N_RUNS, design="switchback")
    peeking = next(n for n in notes if n["problem"] == "peeking")
    assert "1 in 6" in peeking["message"]  # round(1/0.18)
    assert "1 in 7" not in peeking["message"]


def test_guardrails_peeking_falls_back_to_user_level_for_unknown_design():
    sweeps = make_sweeps(("user_level", "peeking", 7, 1.9, 0.145, 0.945))
    notes = guardrails(dict(SIMULATION_DEFAULTS), sweeps, N_RUNS, design="geo")
    peeking = next(n for n in notes if n["problem"] == "peeking")
    assert "1 in 7" in peeking["message"]


def test_guardrails_peeking_responds_to_frequency_and_design():
    sweeps = make_sweeps(
        ("user_level", "peeking", 14, 0.0, 0.20, 0.95),
        ("switchback", "peeking", 14, 0.0, 0.15, 0.95),
    )
    notes = guardrails({**SIMULATION_DEFAULTS, "peek_daily": 14}, sweeps, N_RUNS)
    peeking = next(n for n in notes if n["problem"] == "peeking")
    assert "14 times" in peeking["message"]
    assert "1 in 5" in peeking["message"]  # round(1/0.20)


def test_guardrails_srm_reuses_wording_and_split_check():
    notes = guardrails(
        {**SIMULATION_DEFAULTS, "srm_loss": 0.10}, make_sweeps(), N_RUNS
    )
    srm = next(n for n in notes if n["problem"] == "srm")
    assert srm["title"] == "Some people never get the change"
    assert "10%" in srm["message"]
    assert "50/50" in srm["message"]
    assert "chi-square" in srm["message"]
    assert srm["fixes"]


def test_guardrails_without_peeking_sweep_still_written():
    notes = guardrails(dict(SIMULATION_DEFAULTS), make_sweeps(), N_RUNS)
    peeking = next(n for n in notes if n["problem"] == "peeking")
    assert "7 times" in peeking["message"]
    assert "1 in 20" in peeking["message"]


# ------------------------------------------------------------------ robustness

def test_design_missing_everywhere_is_skipped_and_empty_grid_ok():
    table = crash_test_summary(make_grid(), make_sweeps(), N_RUNS)
    assert table.empty and list(table.columns) == list(SUMMARY_COLUMNS)


def test_nan_metrics_without_note_is_cant_run():
    sweeps = pd.DataFrame(
        [sweep_row("geo", "spillover", 0.3, np.nan, np.nan, np.nan, note="")]
    )
    table = crash_test_summary(
        make_grid(("geo", "none", 0.9)), sweeps, N_RUNS
    )
    row = cell_of(table, "geo", "spillover")
    assert row["verdict"] == "cant_run"
    assert row["headline"] == "Can't run with your setup"
