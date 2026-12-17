"""Offline tests for failure-intensity sweeps (sweeps.py)."""

import math

import pandas as pd
import pytest

from experiment_flight_sim import run_simulation
from experiment_flight_sim.sweeps import (
    FAILURE_SWEEPS,
    SWEEP_COLUMNS,
    break_even,
    break_reasons,
    sweep_block_days,
    sweep_cells,
    sweep_failure,
    sweep_summary,
)
from experiment_flight_sim.validation import pass_limits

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


def test_pass_limits_widen_with_fewer_runs():
    at_200 = pass_limits(200)
    at_500 = pass_limits(500)
    two_se_500 = 2 * math.sqrt(0.05 * 0.95 / 500)
    assert at_500["fpr_max"] == pytest.approx(0.05 + two_se_500)
    assert at_500["coverage_min"] == pytest.approx(0.95 - two_se_500)
    assert at_500["fpr_max"] == pytest.approx(0.069, abs=0.0005)
    assert at_200["fpr_max"] == pytest.approx(0.081, abs=0.0005)
    assert at_200["fpr_max"] > at_500["fpr_max"]
    assert at_200["coverage_min"] < at_500["coverage_min"]
    # No sd_estimate given: bias keeps the fixed 5% limit.
    assert at_200["bias_max_pct"] == at_500["bias_max_pct"] == 5.0
    with pytest.raises(ValueError, match="n_runs"):
        pass_limits(0)


def test_pass_limits_bias_widens_with_sd_estimate():
    # 5 + 300 * sd / (sqrt(n_runs) * |true_effect|)
    wide = pass_limits(200, sd_estimate=0.07, true_effect=0.03)
    expected = 5 + 300 * 0.07 / (math.sqrt(200) * 0.03)
    assert wide["bias_max_pct"] == pytest.approx(expected)  # ~54.5%
    # A precise design (tiny sd) stays close to 5%.
    tight = pass_limits(200, sd_estimate=0.001, true_effect=0.03)
    assert tight["bias_max_pct"] == pytest.approx(5.71, abs=0.05)
    # The fpr/coverage limits do not depend on sd.
    assert wide["fpr_max"] == pass_limits(200)["fpr_max"]
    # Missing or non-finite inputs keep the fixed limit.
    assert pass_limits(200, sd_estimate=None, true_effect=0.03)["bias_max_pct"] == 5.0
    assert pass_limits(200, sd_estimate=0.07, true_effect=None)["bias_max_pct"] == 5.0
    assert pass_limits(200, sd_estimate=float("nan"), true_effect=0.03)["bias_max_pct"] == 5.0
    assert pass_limits(200, sd_estimate=0.07, true_effect=0.0)["bias_max_pct"] == 5.0


def test_break_rule_tolerates_monte_carlo_noise_at_200_runs():
    """FPR 0.075 is noise at 200 runs but a real break at 500."""
    row = {"bias_pct": 0.5, "false_positive_rate": 0.075, "ci_coverage": 0.95}
    assert break_reasons(row, n_runs=200) == []
    assert break_reasons(row, n_runs=500) == ["false positives"]


def test_break_rule_ignores_nan_rows():
    """A design that cannot run the spec never counts as broken."""
    row = {
        "bias_pct": float("nan"),
        "false_positive_rate": float("nan"),
        "ci_coverage": float("nan"),
    }
    assert break_reasons(row, n_runs=200) == []


def test_geo_like_noisy_bias_is_not_a_break():
    """+17% bias from a low-power design is Monte Carlo noise, not a break."""
    row = {
        "bias_pct": 17.0,
        "false_positive_rate": 0.055,
        "ci_coverage": 0.945,
        "sd_estimate": 0.07,
        "true_effect": 0.03,
    }
    assert break_reasons(row, n_runs=200) == []


def test_real_spillover_bias_still_breaks_with_sd_estimate():
    """-29% bias for user_level is far outside its noise band: still a break."""
    row = {
        "bias_pct": -29.0,
        "false_positive_rate": 0.03,
        "ci_coverage": 0.83,
        "sd_estimate": 0.0107,  # user_level is precise: limit ~13% at 3 SE
        "true_effect": 0.03,
    }
    assert "bias" in break_reasons(row, n_runs=200)


def test_sweep_rows_carry_sd_estimate_and_true_effect():
    table = sweep_failure(SPEC, "user_level", "spillover", n_runs=20)
    assert "sd_estimate" in SWEEP_COLUMNS and "true_effect" in SWEEP_COLUMNS
    assert table["sd_estimate"].notna().all()
    assert (table["sd_estimate"] > 0).all()
    assert (table["true_effect"] == SPEC["true_effect"]).all()


def test_block_sweep_returns_note_instead_of_raising_for_impossible_spec():
    # One region: switchback refuses every block length. No exception; each
    # row carries NaN metrics and the reason, and there is no recommendation.
    table, best, note = sweep_block_days({**SPEC, "n_regions": 1}, n_runs=5)
    assert list(table["block_days"]) == [1, 2, 3, 7]
    assert table["bias_pct"].isna().all()
    assert table["note"].str.contains("at least 2 regions or groups").all()
    assert best is None
    assert note == "switchback needs at least 2 regions or groups to switch between"


def test_sweep_with_one_region_returns_note_instead_of_raising():
    table = sweep_failure(
        {**SPEC, "n_regions": 1}, "switchback", "carryover", n_runs=5
    )
    assert list(table.columns) == list(SWEEP_COLUMNS)
    assert len(table) == 3
    assert table["bias_pct"].isna().all()
    assert not table["breaks"].any()
    assert table["note"].str.contains("at least 2 regions or groups").all()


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
    assert break_even(table) == {"threshold": 0.1, "reasons": ["bias"]}


def test_break_even_none_when_never_breaks():
    table = pd.DataFrame(
        {"intensity": [2, 4], "breaks": [False, False], "reasons": [[], []]}
    )
    assert break_even(table) == {"threshold": None, "reasons": []}


def test_break_even_ignores_an_isolated_broken_row():
    # A single noisy row at the pass-rule boundary is not a break.
    table = pd.DataFrame(
        {
            "intensity": [0.1, 0.2, 0.3],
            "breaks": [True, False, False],
            "reasons": [["coverage"], [], []],
        }
    )
    assert break_even(table) == {"threshold": None, "reasons": []}
    # Only the top point broken (no failure at the point below) is ignored too.
    table = pd.DataFrame(
        {
            "intensity": [0.25, 0.5, 0.75],
            "breaks": [False, False, True],
            "reasons": [[], [], ["false positives"]],
        }
    )
    assert break_even(table) == {"threshold": None, "reasons": []}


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
