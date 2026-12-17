"""Offline tests for failure-intensity sweeps (sweeps.py)."""

import pandas as pd

from experiment_flight_sim import run_simulation
from experiment_flight_sim.sweeps import (
    FAILURE_SWEEPS,
    SWEEP_COLUMNS,
    break_even,
    sweep_cells,
    sweep_failure,
    sweep_summary,
)

SPEC = {
    "n_users": 5_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8 / 7.0,
    "true_effect": 0.03,
    "split": 0.5,
}


def test_sweep_config_excludes_srm_and_novelty():
    assert set(FAILURE_SWEEPS) == {"spillover", "peeking", "carryover"}
    assert FAILURE_SWEEPS["spillover"] == (
        "spillover_leak",
        (0.05, 0.1, 0.2, 0.3, 0.5),
    )
    assert FAILURE_SWEEPS["peeking"] == ("peek_daily", (2, 4, 7, 14, 28))
    assert FAILURE_SWEEPS["carryover"] == ("carryover", (0.25, 0.5, 0.75))


def test_sweep_failure_returns_one_row_per_intensity():
    table = sweep_failure(SPEC, "user_level", "spillover", n_runs=20)
    assert list(table.columns) == list(SWEEP_COLUMNS)
    assert table["intensity"].tolist() == [0.05, 0.1, 0.2, 0.3, 0.5]
    assert set(table["param"]) == {"spillover_leak"}
    assert table["breaks"].dtype == bool
    # Spillover pulls the user-level estimate further off as the leak grows.
    assert table["bias_pct"].abs().iloc[-1] > table["bias_pct"].abs().iloc[0]


def test_sweep_default_intensity_matches_grid_cell():
    n_runs = 20
    table = sweep_failure(SPEC, "user_level", "spillover", n_runs=n_runs)
    grid = run_simulation(SPEC, ["user_level"], ["spillover"], n_runs=n_runs, seed=42)
    row = table[table["intensity"] == 0.3].iloc[0]
    assert row["bias_pct"] == grid.loc[0, "bias_pct"]
    assert row["false_positive_rate"] == grid.loc[0, "false_positive_rate"]


def test_break_even_picks_smallest_broken_intensity():
    table = pd.DataFrame(
        {
            "intensity": [0.05, 0.1, 0.2],
            "breaks": [False, True, True],
            "reasons": [[], ["bias"], ["bias", "coverage"]],
        }
    )
    assert break_even(table) == {"threshold": 0.1, "reasons": ["bias"], "noisy_at": None}


def test_break_even_none_when_never_breaks():
    table = pd.DataFrame(
        {"intensity": [2, 4], "breaks": [False, False], "reasons": [[], []]}
    )
    assert break_even(table) == {"threshold": None, "reasons": [], "noisy_at": None}


def test_break_even_ignores_an_isolated_broken_row():
    # A single noisy row at the pass-rule boundary is not a break.
    table = pd.DataFrame(
        {
            "intensity": [0.1, 0.2, 0.3],
            "breaks": [True, False, False],
            "reasons": [["coverage"], [], []],
        }
    )
    assert break_even(table) == {"threshold": None, "reasons": [], "noisy_at": 0.1}
    # Only the top point broken (no failure at the point below) is ignored too.
    table = pd.DataFrame(
        {
            "intensity": [0.25, 0.5, 0.75],
            "breaks": [False, False, True],
            "reasons": [[], [], ["false positives"]],
        }
    )
    assert break_even(table) == {"threshold": None, "reasons": [], "noisy_at": 0.75}


def test_sweep_cells_skips_failures_without_an_intensity():
    table = sweep_cells(
        SPEC, ["user_level"], ["none", "spillover", "srm", "novelty"], n_runs=20
    )
    assert set(table["failure"]) == {"spillover"}
    assert len(table) == 5


def test_sweep_summary_is_json_safe():
    table = sweep_failure(SPEC, "user_level", "spillover", n_runs=20)
    summary = sweep_summary(table)
    assert len(summary) == 1
    row = summary[0]
    assert row["design"] == "user_level"
    assert row["failure"] == "spillover"
    assert row["param"] == "spillover_leak"
    assert len(row["intensities"]) == 5
    assert "breaks_at" in row
    assert isinstance(row["reasons"], list)


def test_sweep_block_days_skips_blocks_longer_than_half_the_test():
    from experiment_flight_sim.sweeps import sweep_block_days

    table, best, note = sweep_block_days(
        {**SPEC, "days": 10, "carryover": 0.5}, n_runs=20
    )
    assert table["block_days"].tolist() == [1, 2, 3]
    assert best in (1, 2, 3)
    empty, none_best, empty_note = sweep_block_days(
        {**SPEC, "days": 1, "carryover": 0.5}, n_runs=20
    )
    assert empty.empty and none_best is None and "at least 2 days" in empty_note


def test_sweep_summary_labels_peeking_as_looks_over_the_whole_test():
    table = sweep_failure(SPEC, "user_level", "peeking", n_runs=10)
    row = sweep_summary(table)[0]
    assert row["param_description"] == "number of looks over the whole test (not per day)"
    assert row["intensity_labels"] == [
        "2 looks", "4 looks", "7 looks", "14 looks", "28 looks"
    ]
    assert row["breaks_at_label"] in row["intensity_labels"] or row["breaks_at"] is None

    spill = sweep_summary(sweep_failure(SPEC, "user_level", "spillover", n_runs=10))[0]
    assert spill["intensity_labels"][0] == "5% leak"
    assert "leaking to control" in spill["param_description"]


def test_sweep_summary_reports_a_noisy_point_separately_from_no_break():
    noisy = pd.DataFrame(
        {
            "design": ["switchback"] * 3,
            "failure": ["spillover"] * 3,
            "param": ["spillover_leak"] * 3,
            "intensity": [0.1, 0.2, 0.3],
            "breaks": [True, False, False],
            "reasons": [["coverage"], [], []],
        }
    )
    row = sweep_summary(noisy)[0]
    assert row["breaks_at"] is None
    assert row["noisy_at"] == 0.1
    assert row["noisy_at_label"] == "10% leak"
    clean = pd.DataFrame(
        {
            "design": ["switchback"] * 2,
            "failure": ["spillover"] * 2,
            "param": ["spillover_leak"] * 2,
            "intensity": [0.1, 0.2],
            "breaks": [False, False],
            "reasons": [[], []],
        }
    )
    clean_row = sweep_summary(clean)[0]
    assert clean_row["noisy_at"] is None and clean_row["noisy_at_label"] is None
