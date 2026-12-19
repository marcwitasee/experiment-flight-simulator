"""Contract tests for the simulation entry point.

These stay green when the real engine replaces the stub: they only assert the
shape and determinism promised in docs/interface-contract.md.
"""

import numpy as np
import pandas as pd
import pytest

from experiment_flight_sim import DESIGNS, FAILURES, RESULT_COLUMNS, run_simulation
from experiment_flight_sim.data import generate_data
from experiment_flight_sim.intake import to_simulation_spec

SPEC = {
    "n_users": 50_000,
    "n_regions": 20,
    "days": 28,
    "baseline": 0.8 / 7.0,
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


def test_sd_estimate_column_on_grid_rows():
    """sd_estimate is the per-run spread: finite for real cells, NaN for stubs."""
    result = run_simulation(SPEC, ["user_level", "cuped"], ["none"], n_runs=10)
    assert "sd_estimate" in result.columns
    by_design = result.set_index("design")["sd_estimate"]
    assert by_design.loc["user_level"] > 0
    assert by_design.loc["cuped"] > 0  # cuped is a real plug-in now
    # Placeholder path (novelty is a cut failure with no plug-in) stays NaN,
    # and cuped (real-only design, no stub numbers) says so in its note.
    stub = run_simulation(SPEC, ["cuped"], ["novelty"], n_runs=10)
    assert np.isnan(stub.loc[0, "sd_estimate"])
    assert "no placeholder numbers" in stub.loc[0, "note"]


def test_deterministic_for_a_seed():
    first = run_simulation(SPEC, list(DESIGNS), list(FAILURES), n_runs=10, seed=7)
    second = run_simulation(SPEC, list(DESIGNS), list(FAILURES), n_runs=10, seed=7)
    # runtime_s is measured wall-clock time, so it legitimately varies.
    pd.testing.assert_frame_equal(
        first.drop(columns="runtime_s"), second.drop(columns="runtime_s")
    )


def test_spillover_pulls_user_level_toward_zero():
    result = run_simulation(SPEC, ["user_level"], ["none", "spillover"], n_runs=50)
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


def test_null_effect_with_stub_designs_does_not_crash():
    """true_effect=0 must not divide by zero in the stub path (audit 2026-12-16)."""
    result = run_simulation(
        {**SPEC, "true_effect": 0.0}, ["user_level", "geo", "cuped"], ["none"], n_runs=5
    )
    assert len(result) == 3
    by_design = result.set_index("design")["bias_pct"]
    assert (by_design == 0.0).all()  # all three run the real engine now

    # The stub path (novelty has no plug-in) still returns NaN bias, not a crash.
    stub = run_simulation(
        {**SPEC, "true_effect": 0.0}, ["cuped"], ["novelty"], n_runs=5
    )
    assert np.isnan(stub.loc[0, "bias_pct"])


def test_switchback_with_one_day_returns_note_instead_of_crashing():
    """days=1 leaves switchback with a single time block: NaN metrics + a note."""
    result = run_simulation({**SPEC, "days": 1}, ["switchback"], ["none"], n_runs=5)
    row = result.iloc[0]
    assert np.isnan(row["bias_pct"])
    assert np.isnan(row["power"])
    assert "switchback needs at least 2 time blocks" in row["note"]


def test_switchback_with_one_region_returns_note_without_warnings():
    """One cluster: treatment can't be separated from cluster effects."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        result = run_simulation(
            {**SPEC, "n_regions": 1}, ["switchback"], ["none"], n_runs=5
        )
    row = result.iloc[0]
    assert np.isnan(row["bias_pct"])
    assert np.isnan(row["power"])
    assert np.isnan(row["ci_coverage"])
    assert row["note"] == "switchback needs at least 2 regions or groups to switch between"


def test_geo_with_one_region_returns_note_instead_of_placeholders():
    result = run_simulation({**SPEC, "n_regions": 1}, ["geo"], ["none"], n_runs=5)
    row = result.iloc[0]
    assert np.isnan(row["bias_pct"])
    assert row["note"] == "geo needs at least 4 regions or groups (2 per side)"


def test_switchback_with_two_regions_still_runs():
    result = run_simulation({**SPEC, "n_regions": 2}, ["switchback"], ["none"], n_runs=5)
    row = result.iloc[0]
    assert row["note"] == ""
    assert not np.isnan(row["bias_pct"])
    assert 0.0 <= row["power"] <= 1.0


def test_baseline_is_per_day_from_intake_to_engine():
    """Intake converts the user's period; the engine consumes the daily value as-is.

    0.8 per unit per week over a 21-day test is 0.8 / 7 per day, so the
    expected total across all units is baseline * days * n_users. This pins
    the spec contract: nobody divides (or forgets to divide) by 7 again.
    """
    values = {
        "baseline": 0.8,
        "baseline_period": "week",
        "duration_days": 21,
        "n_users": 10_000,
        "minimum_effect_pct": 3.0,
        "metric_type": "count",
        "target_level": "user",
    }
    spec = to_simulation_spec(values)
    assert spec["baseline"] == pytest.approx(0.8 / 7.0)  # per unit per day
    rng = np.random.default_rng(7)
    data = generate_data(spec, rng)
    # Day-of-week weights and unit/cluster multipliers average to ~1, so the
    # grand total matches baseline * days * n_users up to sampling noise.
    expected = 0.8 / 7.0 * 21 * 10_000
    assert data["base_rate"].sum() == pytest.approx(expected, rel=0.02)


def test_default_jobs_capped_by_memory_headroom(monkeypatch):
    """In a memory-capped container the pool never outgrows free memory."""
    from experiment_flight_sim import simulation

    monkeypatch.setattr(simulation, "_available_cpus", lambda: 32)
    monkeypatch.setattr(simulation, "_memory_headroom_mb", lambda: 600)
    assert simulation._default_jobs(8) == 600 // simulation.WORKER_MEMORY_MB
    monkeypatch.setattr(simulation, "_memory_headroom_mb", lambda: 50)
    assert simulation._default_jobs(8) == 1  # never zero workers
    monkeypatch.setattr(simulation, "_memory_headroom_mb", lambda: None)
    assert simulation._default_jobs(8) == 8  # no cgroup: CPU-bound only
    assert simulation._default_jobs(2) == 2
