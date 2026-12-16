"""Contract tests for the simulation entry point.

These stay green when the real engine replaces the stub: they only assert the
shape and determinism promised in docs/interface-contract.md.
"""

import pandas as pd
import pytest

from experiment_flight_sim import DESIGNS, FAILURES, RESULT_COLUMNS, run_simulation

SPEC = {
    "n_users": 50_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8,
    "true_effect": 0.03,
    "split": 0.5,
}


def test_one_row_per_cell():
    result = run_simulation(SPEC, ["user_level", "switchback"], ["none", "spillover"], n_runs=20)
    assert isinstance(result, pd.DataFrame)
    assert len(result) == 4
    assert list(result.columns) == list(RESULT_COLUMNS)
    assert set(result["design"]) == {"user_level", "switchback"}
    assert set(result["failure"]) == {"none", "spillover"}


def test_deterministic_for_a_seed():
    first = run_simulation(SPEC, list(DESIGNS), list(FAILURES), n_runs=10, seed=7)
    second = run_simulation(SPEC, list(DESIGNS), list(FAILURES), n_runs=10, seed=7)
    # runtime_s is measured wall-clock time, so it legitimately varies.
    pd.testing.assert_frame_equal(
        first.drop(columns="runtime_s"), second.drop(columns="runtime_s")
    )


def test_spillover_pulls_user_level_toward_zero():
    result = run_simulation(SPEC, ["user_level"], ["none", "spillover"])
    by_failure = result.set_index("failure")
    assert by_failure.loc["spillover", "mean_estimate"] < by_failure.loc["none", "mean_estimate"]


def test_rejects_unknown_design():
    with pytest.raises(ValueError, match="unknown design"):
        run_simulation(SPEC, ["hollywood"], ["none"])


def test_rejects_unknown_failure():
    with pytest.raises(ValueError, match="unknown failure"):
        run_simulation(SPEC, ["user_level"], ["meteor"])


def test_rejects_non_positive_runs():
    with pytest.raises(ValueError, match="n_runs"):
        run_simulation(SPEC, ["user_level"], ["none"], n_runs=0)
