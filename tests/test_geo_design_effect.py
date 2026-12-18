"""Design-effect tests for the geo (cluster) design and the data generator."""

import numpy as np
import pytest

from experiment_flight_sim import data
from experiment_flight_sim.analytic import geo_design_effect
from experiment_flight_sim.data import apply_effect, draw_outcomes, generate_data
from experiment_flight_sim.designs import geo, user_level
from experiment_flight_sim.engine import simulate_runs

BASE = 0.8 / 7.0
DAYS = 28
N_CITIES = 20
APP_USERS = 50_000
ICC_SEED = 20261222
RATIO_SEED = 20261217


def _spec(n_users: int) -> dict:
    return {
        "n_users": n_users,
        "n_regions": N_CITIES,
        "days": DAYS,
        "baseline": BASE,
        "true_effect": 0.0,
        "split": 0.5,
    }


def _anova_icc(n_users: int, reps: int, seed: int = ICC_SEED) -> float:
    """Mean one-way ANOVA ICC of per-user totals by city over ``reps`` datasets."""
    rng = np.random.default_rng(seed)
    spec = _spec(n_users)
    values: list[float] = []
    for _ in range(reps):
        frame = generate_data(spec, rng, grain="unit")
        frame["treated"] = 0
        frame = apply_effect(frame, 0.0)
        frame = draw_outcomes(frame, rng)
        y = frame["outcome"].to_numpy(dtype=float)
        cluster = frame["cluster_id"].to_numpy()
        n = len(y)
        counts = np.bincount(cluster, minlength=N_CITIES)
        sums = np.bincount(cluster, weights=y, minlength=N_CITIES)
        sums_sq = np.bincount(cluster, weights=y * y, minlength=N_CITIES)
        grand = y.mean()
        msb = np.sum(counts * (sums / counts - grand) ** 2) / (N_CITIES - 1)
        msw = np.sum(sums_sq - sums**2 / counts) / (n - N_CITIES)
        # Effective cluster size for unequal cluster sizes.
        m0 = (n - np.sum(counts**2) / n) / (N_CITIES - 1)
        values.append((msb - msw) / (msb + (m0 - 1.0) * msw))
    return float(np.mean(values))


def test_generator_has_cluster_effect(monkeypatch):
    icc = _anova_icc(5_000, reps=40)
    assert 0.018 <= icc <= 0.036  # analytic ICC at app defaults is 0.0269
    # With no city-level multiplier the same generator shows no ICC.
    monkeypatch.setattr(data, "CLUSTER_SD", 0.0)
    assert abs(_anova_icc(5_000, reps=40)) < 0.005


@pytest.mark.parametrize(
    ("n_users", "n_runs", "reps"),
    [(5_000, 800, 40), (APP_USERS, 300, 20)],
    ids=["5k-users", "app-defaults"],
)
def test_geo_variance_matches_design_effect(n_users, n_runs, reps):
    spec = _spec(n_users)
    icc = _anova_icc(n_users, reps=reps)
    predicted = 1.0 + (n_users / N_CITIES - 1.0) * icc
    geo_effects = simulate_runs(
        geo, None, spec, 0.0, n_runs, np.random.default_rng([RATIO_SEED, 1])
    )["effects"]
    user_effects = simulate_runs(
        user_level, None, spec, 0.0, n_runs, np.random.default_rng([RATIO_SEED, 2])
    )["effects"]
    ratio = float(np.var(geo_effects, ddof=1) / np.var(user_effects, ddof=1))
    assert 0.75 * predicted <= ratio <= 1.25 * predicted


def test_geo_design_effect_matches_empirical_at_app_defaults():
    spec = _spec(APP_USERS)
    icc = _anova_icc(APP_USERS, reps=200)
    empirical = (1.0 + (APP_USERS / N_CITIES - 1.0) * icc) * N_CITIES / (N_CITIES - 1)
    analytic = geo_design_effect(spec)
    assert abs(analytic - empirical) / empirical < 0.10
