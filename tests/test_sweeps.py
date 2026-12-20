"""Offline tests for failure-intensity sweeps (sweeps.py)."""

import math

import pandas as pd
import pytest

from experiment_flight_sim import run_simulation
from experiment_flight_sim.sweeps import (
    FAILURE_SWEEPS,
    SWEEP_COLUMNS,
    _sweep_jobs,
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


def test_sweep_block_days_needs_two_turns_of_each_version():
    """#28: only lengths with days // block >= 4 (2 turns of each version)."""
    from experiment_flight_sim.sweeps import sweep_block_days

    # 10 days: 1-day (10 blocks) and 2-day (5 blocks); 3-day has 3 blocks.
    table, best, _note = sweep_block_days(
        {**SPEC, "days": 10, "carryover": 0.5}, n_runs=20
    )
    assert table["block_days"].tolist() == [1, 2]
    assert best in (1, 2)
    # 28 days: 7-day turns give exactly 4 blocks, so they stay in.
    full, _best, _note = sweep_block_days(
        {**SPEC, "days": 28, "carryover": 0.5}, n_runs=20
    )
    assert full["block_days"].tolist() == [1, 2, 3, 7]
    # 21 days: 7-day turns leave only 3 blocks.
    short, _best, _note = sweep_block_days(
        {**SPEC, "days": 21, "carryover": 0.5}, n_runs=20
    )
    assert short["block_days"].tolist() == [1, 2, 3]
    empty, none_best, empty_note = sweep_block_days(
        {**SPEC, "days": 3, "carryover": 0.5}, n_runs=20
    )
    assert empty.empty and none_best is None
    assert "at least 4 days" in empty_note and "2 turns of each version" in empty_note


def test_block_sweep_picks_the_lowest_bias_length(monkeypatch):
    """#28: a clearly biased short block never beats a low-bias longer one,
    even when its Monte Carlo noise band would call it 'within the limit'."""
    import experiment_flight_sim.sweeps as sweeps_mod

    biases = {1: -34.0, 2: -20.0, 3: -17.0, 7: -2.0}
    sd = {1: 0.0005, 2: 0.0005, 3: 0.07, 7: 0.0005}  # 3-day row: very wide band

    def fake_row(args):
        _spec, block, _n_runs, _seed = args
        return {
            "block_days": block,
            "bias_pct": biases[block],
            "power": 0.9,
            "ci_coverage": 0.95,
            "false_positive_rate": 0.05,
            "sd_estimate": sd[block],
            "true_effect": 0.03,
            "note": "",
        }

    monkeypatch.setattr(sweeps_mod, "_block_row", fake_row)
    table, best, note = sweep_block_days(SPEC, n_runs=20)
    assert table["block_days"].tolist() == [1, 2, 3, 7]
    assert best == 7
    assert note is None
    reason = sweeps_mod.block_reason(table, best)
    assert reason.startswith("Recommended 7-day turns: lowest bias (about -2%")
    assert "1, 2, 3, 7 days" in reason and "2 turns of each version" in reason
    assert sweeps_mod.block_reason(table, None) == ""


def test_block_sweep_washout_note_when_even_the_best_length_is_biased(monkeypatch):
    import experiment_flight_sim.sweeps as sweeps_mod

    def fake_row(args):
        _spec, block, _n_runs, _seed = args
        return {
            "block_days": block,
            "bias_pct": -40.0 + block,
            "power": 0.9,
            "ci_coverage": 0.95,
            "false_positive_rate": 0.05,
            "sd_estimate": 0.0005,
            "true_effect": 0.03,
            "note": "",
        }

    monkeypatch.setattr(sweeps_mod, "_block_row", fake_row)
    _table, best, note = sweep_block_days(SPEC, n_runs=20)
    assert best == 7  # lowest |bias| = -33%, still far outside the limit
    assert note == sweeps_mod.WASHOUT_NOTE


def test_peeking_sweep_never_tests_more_looks_than_days():
    """#12: a 21-day test cannot look 28 times."""
    from experiment_flight_sim.sweeps import sweep_values

    assert sweep_values({**SPEC, "days": 21}, "peeking") == (2.0, 4.0, 7.0, 14.0)
    assert sweep_values({**SPEC, "days": 28}, "peeking") == (2.0, 4.0, 7.0, 14.0, 28.0)
    assert sweep_values({**SPEC, "days": 5}, "peeking") == (2.0, 4.0)
    assert sweep_values({**SPEC, "days": 21}, "spillover") == (0.05, 0.1, 0.2, 0.3, 0.5)
    jobs = _sweep_jobs({**SPEC, "days": 21}, ["user_level"], ["peeking"], 200, 42)
    assert sorted({job[4] for job in jobs}) == [2.0, 4.0, 7.0, 14.0]
    table = sweep_failure({**SPEC, "days": 21}, "user_level", "peeking", n_runs=10)
    assert table["intensity"].tolist() == [2.0, 4.0, 7.0, 14.0]
    cells = sweep_cells({**SPEC, "days": 21}, ["user_level"], ["peeking"], n_runs=10)
    assert cells["intensity"].tolist() == [2.0, 4.0, 7.0, 14.0]


def test_carryover_sweep_summary_only_covers_switchback():
    """#19: carryover only applies to switchback, so only it is summarised."""
    rows = []
    for design in ("user_level", "switchback"):
        for value, bias in ((0.25, -34.0), (0.5, -60.0)):
            rows.append({
                "design": design,
                "failure": "carryover",
                "param": "carryover",
                "intensity": value,
                "breaks": True,
                "reasons": ["bias"],
                "bias_pct": bias,
            })
    summary = sweep_summary(pd.DataFrame(rows))
    assert [(row["failure"], row["design"]) for row in summary] == [
        ("carryover", "switchback")
    ]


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


def test_sweep_cells_reuses_grid_rows_for_default_intensity(monkeypatch):
    import experiment_flight_sim.sweeps as sweeps_mod

    spec = {**SPEC, "n_users": 5_000}
    grid = run_simulation(
        spec, ["user_level"], ["none", "spillover", "carryover"], n_runs=20, seed=42
    )
    plain = sweep_cells(spec, ["user_level"], ["spillover", "carryover"], n_runs=20, seed=42)
    calls = []
    real = sweeps_mod._sweep_row

    def counting(args):
        calls.append(args)
        return real(args)

    monkeypatch.setattr(sweeps_mod, "_sweep_row", counting)
    reused = sweep_cells(
        spec,
        ["user_level"],
        ["spillover", "carryover"],
        n_runs=20,
        seed=42,
        grid_results=grid,
    )
    # 5 spillover + 3 carryover points; the defaults (0.3, 0.5) come from the grid.
    assert len(calls) == 6
    defaults = {"spillover_leak": 0.30, "peek_daily": 7.0, "carryover": 0.50}
    assert all(args[4] != defaults[args[3]] for args in calls)
    pd.testing.assert_frame_equal(reused.reset_index(drop=True), plain.reset_index(drop=True))


def test_sweep_reuses_the_spec_default_not_a_hard_coded_one(monkeypatch):
    import experiment_flight_sim.sweeps as sweeps_mod

    spec = {**SPEC, "n_users": 5_000, "carryover": 0.75}
    grid = run_simulation(spec, ["user_level"], ["none", "carryover"], n_runs=20, seed=42)
    calls = []
    real = sweeps_mod._sweep_row
    monkeypatch.setattr(
        sweeps_mod, "_sweep_row", lambda args: (calls.append(args), real(args))[1]
    )
    reused = sweep_cells(
        spec, ["user_level"], ["carryover"], n_runs=20, seed=42, grid_results=grid
    )
    assert len(calls) == 2  # 0.25 and 0.5 simulated; the spec's 0.75 is reused
    row = reused[reused["intensity"] == 0.75].iloc[0]
    grid_row = grid[grid["failure"] == "carryover"].iloc[0]
    assert row["bias_pct"] == pytest.approx(grid_row["bias_pct"])
    assert row["ci_coverage"] == pytest.approx(grid_row["ci_coverage"])


def test_no_sweep_job_duplicates_a_grid_cell_on_the_s1_spec():
    s1 = {
        **SPEC,
        "n_users": 50_000,
        "n_regions": 20,
        "days": 28,
        "baseline": 0.8 / 7.0,
        "true_effect": 0.03,
    }
    designs = ["user_level", "switchback"]
    failures = ["none", "spillover", "peeking", "carryover"]
    plain = _sweep_jobs(s1, designs, failures, 200, 42)
    assert len(plain) == 26
    skip = {(d, f) for d in designs for f in ("spillover", "peeking", "carryover")}
    reuse = _sweep_jobs(s1, designs, failures, 200, 42, skip_keys=skip)
    assert len(reuse) == 20
    defaults = {"spillover_leak": 0.30, "peek_daily": 7.0, "carryover": 0.50}
    assert all(args[4] != defaults[args[3]] for args in reuse)
    skipped = [args for args in plain if args not in reuse]
    assert len(skipped) == 6
    assert all(args[4] == defaults[args[3]] for args in skipped)


def test_reuse_keeps_the_same_break_even():
    spec = {**SPEC, "n_users": 5_000}
    designs = ["user_level", "switchback"]
    failures = ["none", "spillover", "carryover"]
    grid = run_simulation(spec, designs, failures, n_runs=20, seed=42)
    plain = sweep_cells(spec, designs, failures, n_runs=20, seed=42)
    reused = sweep_cells(spec, designs, failures, n_runs=20, seed=42, grid_results=grid)
    for (failure, design), group in plain.groupby(["failure", "design"]):
        group_reused = reused[
            (reused["failure"] == failure) & (reused["design"] == design)
        ]
        assert break_even(group) == break_even(group_reused)
    pd.testing.assert_frame_equal(reused.reset_index(drop=True), plain.reset_index(drop=True))


def test_sweep_block_days_reuses_grid_row_for_default_block(monkeypatch):
    import experiment_flight_sim.sweeps as sweeps_mod

    spec = {**SPEC, "n_users": 5_000, "carryover": 0.5}
    grid = run_simulation(spec, ["switchback"], ["carryover"], n_runs=20, seed=42)
    calls = []
    real = sweeps_mod._block_row
    monkeypatch.setattr(
        sweeps_mod, "_block_row", lambda args: (calls.append(args), real(args))[1]
    )
    table, best, _note = sweep_block_days(spec, n_runs=20, seed=42, grid_results=grid)
    assert len(calls) == 3  # blocks 2, 3, 7 simulated; block 1 reused from the grid
    assert table["block_days"].tolist() == [1, 2, 3, 7]
    row1 = table[table["block_days"] == 1].iloc[0]
    grid_row = grid.iloc[0]
    assert row1["bias_pct"] == pytest.approx(grid_row["bias_pct"])
    assert row1["ci_coverage"] == pytest.approx(grid_row["ci_coverage"])
    assert best in (1, 2, 3, 7)
