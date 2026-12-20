"""Pure scoring tests for redteam_score (no sandbox, so they run on Windows)."""

import math

import pytest

from experiment_flight_sim.redteam import (
    NO_FIX_MESSAGE,
    AttackIdea,
    AttackResult,
    RedTeamReport,
    suggest_fix_for_attack,
)
from experiment_flight_sim.redteam_score import (
    BROKE,
    COULDN_T_SCORE,
    HELD,
    MAX_PLAUSIBLE_BIAS_PCT,
    TOO_NOISY,
    damage_score,
    passes,
    score_row,
)
from experiment_flight_sim.validation import pass_limits

BASE = {
    "design": "switchback",
    "n_runs": 200,
    "true_effect": 0.03,
    # No spread given: the pass limits stay at the plain 5% bias band (a
    # spread of 0 is "degenerate" under #9, so it is not a neutral placeholder).
    "sd_estimate": None,
    "bias_pct": 0.0,
    "false_positive_rate": 0.05,
    "power": 0.9,
    "ci_coverage": 0.95,
    "note": "",
}


def row(**overrides):
    return {**BASE, **overrides}


# ------------------------------------------------------------------ verdicts
def test_held_when_inside_the_limits():
    verdict = score_row(row(bias_pct=1.0), row())
    assert verdict["verdict"] == HELD
    assert verdict["reason"] == "held up"
    assert verdict["damage"] == 0.0
    assert verdict["passes"] is True
    assert verdict["reasons"] == []


def test_broke_by_underestimating_bias():
    verdict = score_row(row(bias_pct=-38.0), row())
    assert verdict["verdict"] == BROKE
    assert verdict["reason"] == "underestimates the lift by about 38% (bias)"
    limits = pass_limits(200, 0.0, 0.03)
    expected = (38.0 - limits["bias_max_pct"]) / limits["bias_max_pct"]
    assert verdict["damage"] == pytest.approx(expected, abs=1e-4)
    assert verdict["passes"] is False


def test_broke_by_overestimating_bias():
    verdict = score_row(row(bias_pct=57.0), row())
    assert verdict["verdict"] == BROKE
    assert verdict["reason"] == "overestimates the lift by about 57% (bias)"


def test_broke_by_false_positives_always_includes_the_rate():
    verdict = score_row(row(false_positive_rate=0.15), row())
    assert verdict["verdict"] == BROKE
    assert verdict["reason"] == (
        "shows wins that aren't real: calls a win ~15% of the time when "
        "there's no effect (false positives)"
    )


def test_broke_by_coverage():
    verdict = score_row(row(ci_coverage=0.85), row())
    assert verdict["verdict"] == BROKE
    assert verdict["reason"] == (
        "its 95% range misses the true effect too often — holds only "
        "~85% of the time (coverage)"
    )


def test_multiple_reasons_are_joined_in_order():
    verdict = score_row(
        row(bias_pct=-38.0, false_positive_rate=0.15, ci_coverage=0.85), row()
    )
    parts = verdict["reason"].split("; ")
    assert parts[0].endswith("(bias)")
    assert "(false positives)" in parts[1]
    assert parts[2].endswith("(coverage)")
    assert verdict["reasons"] == ["bias", "false positives", "coverage"]


# --------------------------------------------------------------- noise-aware
def test_limits_follow_pass_limits_not_fixed_bands():
    # 12% bias is a break at 500 runs with no noise, but inside the widened
    # limit at 200 runs when the design's own sd is large.
    quiet = row(bias_pct=12.0, n_runs=500, sd_estimate=None)
    noisy = row(bias_pct=12.0, n_runs=200, sd_estimate=0.02)
    assert pass_limits(200, 0.02, 0.03)["bias_max_pct"] > 12.0
    assert score_row(quiet, row(n_runs=500))["verdict"] == BROKE
    assert score_row(noisy, row())["verdict"] == HELD


def test_run_count_widens_rate_limits():
    # 7.5% false positives: inside the 200-run band (8.1%), outside the 500-run
    # band (6.9%).
    assert score_row(row(false_positive_rate=0.075, n_runs=200), row())["verdict"] == HELD
    assert (
        score_row(row(false_positive_rate=0.075, n_runs=500), row(n_runs=500))["verdict"]
        == BROKE
    )


# ------------------------------------------------------------- couldn't score
def test_runtime_error_is_couldnt_run_with_error_type():
    verdict = score_row(
        row(bias_pct=float("nan"), note="MemoryError: unable to allocate array"),
        row(),
    )
    assert verdict["verdict"] == COULDN_T_SCORE
    assert verdict["reason"] == "Couldn't run: the demo server ran out of memory"
    assert math.isnan(verdict["damage"])
    assert verdict["passes"] is False


def test_other_runtime_error_names_the_error_type():
    verdict = score_row(
        row(bias_pct=float("nan"), note="ZeroDivisionError: division by zero"), row()
    )
    assert verdict["verdict"] == COULDN_T_SCORE
    assert verdict["reason"] == "couldn't run (ZeroDivisionError)"


def test_design_refusal_uses_the_note():
    note = "geo needs at least 4 regions or groups (2 per side)"
    baseline = row(design="geo", bias_pct=float("nan"), note=note)
    verdict = score_row(
        row(design="geo", bias_pct=float("nan"), note=f"ValueError: {note}"), baseline
    )
    assert verdict["verdict"] == COULDN_T_SCORE
    assert verdict["reason"] == f"this design can't run here: {note}"


def test_design_refusal_recognised_without_a_baseline():
    note = "switchback needs at least 2 time blocks (days >= 2 x block_days)"
    verdict = score_row(
        row(bias_pct=float("nan"), note=f"ValueError: {note}"), baseline=None
    )
    assert verdict["verdict"] == COULDN_T_SCORE
    assert verdict["reason"] == f"this design can't run here: {note}"


def test_attack_error_on_a_refusing_design_is_still_a_runtime_error():
    baseline = row(design="geo", bias_pct=float("nan"), note="geo needs at least 4 regions")
    verdict = score_row(
        row(design="geo", bias_pct=float("nan"), note="MemoryError: out of memory"),
        baseline,
    )
    assert verdict["verdict"] == COULDN_T_SCORE
    assert verdict["reason"] == "Couldn't run: the demo server ran out of memory"


def test_missing_or_nan_metrics_are_couldnt_measure():
    for bad in (
        row(bias_pct=float("nan")),
        row(false_positive_rate=float("nan")),
        row(ci_coverage=None),
        {k: v for k, v in row().items() if k != "ci_coverage"},
    ):
        verdict = score_row(bad, row())
        assert verdict["verdict"] == COULDN_T_SCORE
        assert verdict["reason"] == "couldn't measure the result"
        assert math.isnan(verdict["damage"])


def test_implausible_bias_is_couldnt_score_but_the_boundary_is_scored():
    assert MAX_PLAUSIBLE_BIAS_PCT == 300.0
    over = score_row(row(bias_pct=MAX_PLAUSIBLE_BIAS_PCT + 1), row())
    assert over["verdict"] == COULDN_T_SCORE
    assert over["reason"] == (
        "result not believable (bias over 300%), check the attack's code"
    )
    edge = score_row(row(bias_pct=-MAX_PLAUSIBLE_BIAS_PCT), row())
    assert edge["verdict"] == BROKE
    assert edge["reasons"] == ["bias"]


# ------------------------------------------------------ baseline-relative rule
def test_baseline_already_outside_limit_is_not_blamed_on_the_attack():
    baseline = row(bias_pct=-20.0)
    # Same or smaller bias than the baseline: the design held.
    assert score_row(row(bias_pct=-19.0), baseline)["verdict"] == HELD
    assert score_row(row(bias_pct=-20.0), baseline)["verdict"] == HELD
    # Slightly worse than a baseline that already fails: still held, because
    # the attack added less than one more full limit of excess.
    slightly = score_row(row(bias_pct=-21.0), baseline)
    assert slightly["verdict"] == HELD
    assert slightly["reason"] == "held up"
    assert slightly["damage"] == 0.0
    # -24% is 0.8 of a limit worse than -20%: still held.
    assert score_row(row(bias_pct=-24.0), baseline)["verdict"] == HELD
    # One full limit worse (-25% vs -20%: excess 4 vs 3): broke.
    boundary = score_row(row(bias_pct=-25.0), baseline)
    assert boundary["verdict"] == BROKE
    assert boundary["damage"] == pytest.approx(1.0, abs=1e-4)


def test_baseline_already_outside_limit_breaks_with_new_wording():
    baseline = row(bias_pct=-20.0)
    worse = score_row(row(bias_pct=-30.0), baseline)
    assert worse["verdict"] == BROKE
    assert worse["reason"] == (
        "makes an existing problem worse: underestimates the lift by about "
        "30% vs 20% with no attack (bias)"
    )
    limit = pass_limits(200, 0.0, 0.03)["bias_max_pct"]
    assert worse["damage"] == pytest.approx((30.0 - 20.0) / limit, abs=1e-4)


def test_baseline_already_over_fpr_limit_uses_new_wording():
    # 200-run false-positive limit is ~0.0808; the baseline is already at 0.12.
    baseline = row(false_positive_rate=0.12)
    assert score_row(row(false_positive_rate=0.15), baseline)["verdict"] == HELD
    worse = score_row(row(false_positive_rate=0.25), baseline)
    assert worse["verdict"] == BROKE
    assert worse["reason"].startswith("makes an existing problem worse: shows wins")
    assert "25% of the time vs ~12% with no attack (false positives)" in worse["reason"]


def test_missing_baseline_scores_against_absolute_limits():
    verdict = score_row(row(bias_pct=30.0), baseline=None)
    assert verdict["verdict"] == BROKE
    limit = pass_limits(200, 0.0, 0.03)["bias_max_pct"]
    assert verdict["damage"] == pytest.approx((30.0 - limit) / limit, abs=1e-4)


# ------------------------------------------------------------ ranking helpers
def _report(rows_by_attack, baseline_rows=None, recommended="switchback"):
    attacks = []
    for slug, rows in rows_by_attack.items():
        idea = AttackIdea(
            slug=slug,
            title=slug.replace("_", " ").title(),
            mechanism="mechanism",
            intensity_key="k",
            default_intensity=0.3,
            brief="brief",
        )
        attacks.append(AttackResult(idea, "valid", rows=rows))
    return RedTeamReport(
        status="ok",
        recommended_design=recommended,
        designs=["switchback", "user_level"],
        attacks=attacks,
        n_runs=200,
        baseline_rows=baseline_rows if baseline_rows is not None else [row()],
    )


def test_ranking_order_broke_by_damage_then_held_then_couldnt_score():
    report = _report(
        {
            "small_break": [row(bias_pct=-10.0)],
            "big_break": [row(bias_pct=-40.0)],
            "held_one": [row(bias_pct=1.0)],
            "broken_code": [row(bias_pct=float("nan"), note="MemoryError: oom")],
        }
    )
    ranked = report.ranked()
    assert list(ranked["attack"]) == ["big_break", "small_break", "held_one", "broken_code"]
    assert list(ranked["verdict"]) == [BROKE, BROKE, HELD, COULDN_T_SCORE]
    assert ranked["damage"].iloc[0] > ranked["damage"].iloc[1] > 0
    assert ranked["damage"].iloc[2] == 0.0
    assert math.isnan(ranked["damage"].iloc[3])
    assert list(ranked["breaks_recommended"]) == [True, True, False, False]
    assert ranked["reason"].iloc[2] == "held up"


def test_ranked_uses_the_recommended_design_only():
    report = _report(
        {
            "other_only": [row(design="user_level", bias_pct=-40.0)],
            "on_target": [row(bias_pct=-40.0)],
        }
    )
    ranked = report.ranked()
    by_attack = ranked.set_index("attack")
    assert by_attack.loc["on_target", "verdict"] == BROKE
    other = by_attack.loc["other_only"]
    assert other["verdict"] == COULDN_T_SCORE
    assert other["reason"] == "not scored on the recommended design"
    assert other["design"] == "switchback"
    assert math.isnan(other["damage"])
    # The other design's numbers are still in the raw metrics table.
    assert set(report.metrics()["design"]) == {"switchback", "user_level"}
    # The design override still works for callers.
    override = report.ranked(design="user_level").set_index("attack")
    assert override.loc["other_only", "verdict"] == BROKE


def test_custom_score_fn_still_overrides_damage():
    report = _report({"one": [row(bias_pct=-40.0)]})
    custom = report.ranked(score_fn=lambda metrics: 2.5)
    assert (custom["damage"] == 2.5).all()
    assert custom["verdict"].iloc[0] == BROKE


def test_ranked_against_baseline_rows():
    baseline = row(bias_pct=-20.0)
    report = _report(
        {
            "slightly_worse": [row(bias_pct=-21.0)],
            "much_worse": [row(bias_pct=-30.0)],
        },
        baseline_rows=[baseline],
    )
    ranked = report.ranked().set_index("attack")
    assert ranked.loc["slightly_worse", "verdict"] == HELD
    assert ranked.loc["much_worse", "verdict"] == BROKE
    assert ranked.loc["much_worse", "reason"] == (
        "makes an existing problem worse: underestimates the lift by about "
        "30% vs 20% with no attack (bias)"
    )
    assert list(report.ranked()["attack"]) == ["much_worse", "slightly_worse"]


def test_damage_score_and_passes_keep_their_one_argument_forms():
    clean = {"bias_pct": 1.0, "false_positive_rate": 0.05, "ci_coverage": 0.95}
    biased = {"bias_pct": 30.0, "false_positive_rate": 0.05, "ci_coverage": 0.95}
    leaky = {"bias_pct": 0.0, "false_positive_rate": 0.12, "ci_coverage": 0.95}
    nan_row = {
        "bias_pct": float("nan"),
        "false_positive_rate": float("nan"),
        "ci_coverage": float("nan"),
    }
    assert passes(clean) and damage_score(clean) == 0.0
    assert not passes(biased) and damage_score(biased) == pytest.approx(5.0)
    assert not passes(leaky) and damage_score(leaky) > 0
    assert not passes(nan_row) and math.isnan(damage_score(nan_row))


# ------------------------------------------------------------ fix suggestion
def _fix_report(attack_rows, designs=None, baselines=None, recommended="switchback"):
    idea = AttackIdea("backlog", "Backlog", "m", "k", 0.3, "b")
    attack = AttackResult(idea, "valid", rows=attack_rows)
    report = RedTeamReport(
        status="ok",
        recommended_design=recommended,
        designs=designs or ["switchback", "user_level", "geo"],
        attacks=[attack],
        n_runs=200,
        baseline_rows=baselines if baselines is not None else [row()],
    )
    return report, attack


def test_fix_suggests_an_alternative_that_held_in_designs_order():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="geo", bias_pct=1.0),
            row(design="user_level", bias_pct=2.0),
        ]
    )
    # report.designs order puts user_level before geo, so it wins.
    assert suggest_fix_for_attack(report, attack) == (
        "Use Split people — it held against this attack"
    )
    # group_label gives the user's word for groups.
    assert suggest_fix_for_attack(report, attack, group_label="city") == (
        "Use Split people — it held against this attack"
    )
    report.designs = ["switchback", "geo", "user_level"]
    assert suggest_fix_for_attack(report, attack, group_label="city") == (
        "Use Split whole cities — it held against this attack"
    )


def test_fix_is_honest_when_every_design_broke():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=-25.0),
            row(design="geo", bias_pct=-20.0),
        ]
    )
    assert suggest_fix_for_attack(report, attack) == (
        "No design both holds up and has enough power to detect your effect"
    )


def test_fix_is_honest_when_only_the_recommended_design_was_simulated():
    report, attack = _fix_report(
        [row(design="switchback", bias_pct=-30.0)],
        designs=["switchback"],
    )
    assert suggest_fix_for_attack(report, attack) == (
        "No design both holds up and has enough power to detect your effect"
    )


def test_fix_skips_alternatives_that_couldnt_score():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=float("nan"), note="MemoryError: oom"),
            row(design="geo", bias_pct=1.0),
        ]
    )
    assert suggest_fix_for_attack(report, attack) == (
        "Use Split whole regions — it held against this attack"
    )


def test_fix_requires_the_absolute_limits_no_baseline_credit():
    # user_level's no-failure baseline is already badly biased; the attack adds
    # less than one more limit of excess there, so the incremental rule would
    # call it "held". A suggested fix must pass the ABSOLUTE limits on its own
    # row: a design whose numbers are already misleading is not a fix.
    baselines = [
        row(design="switchback", bias_pct=0.0),
        row(design="user_level", bias_pct=-20.0),
    ]
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=-21.0),
        ],
        designs=["switchback", "user_level"],
        baselines=baselines,
    )
    assert suggest_fix_for_attack(report, attack) == (
        "No design both holds up and has enough power to detect your effect"
    )


def test_fix_skips_alternatives_that_are_underpowered():
    # The alternative holds against the attack, but with power 0.5 it cannot
    # detect the user's effect: suggesting it would trade one problem for
    # another. (summary.py calls power < 0.5 "too small to detect"; a fix must
    # reach MIN_POWER_FOR_FIX = 0.8.)
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=2.0, power=0.5),
        ],
        designs=["switchback", "user_level"],
    )
    assert suggest_fix_for_attack(report, attack) == (
        "No design both holds up and has enough power to detect your effect"
    )
    # The same report with a well-powered alternative suggests it.
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=2.0, power=0.85),
        ],
        designs=["switchback", "user_level"],
    )
    assert suggest_fix_for_attack(report, attack) == (
        "Use Split people — it held against this attack"
    )


def test_fix_is_none_for_held_couldnt_score_and_rejected_attacks():
    held_report, held_attack = _fix_report([row(design="switchback", bias_pct=1.0)])
    assert suggest_fix_for_attack(held_report, held_attack) is None
    bad_report, bad_attack = _fix_report(
        [row(design="switchback", bias_pct=float("nan"), note="MemoryError: oom")]
    )
    assert suggest_fix_for_attack(bad_report, bad_attack) is None
    rejected = AttackResult(held_attack.idea, "rejected", error="moves_results: x")
    assert suggest_fix_for_attack(held_report, rejected) is None


def test_fix_never_suggests_cuped_for_a_dropout_attack():
    """CUPED is a power booster, not an SRM fix (S11).

    Under an attack that drops treated users, user_level breaks outright while
    CUPED's pre-period covariate partly masks who dropped out, so its row stays
    inside the limits. Suggesting CUPED as the fix would repeat the SRM trap:
    the design is not more robust, its bias is only partly corrected.
    """
    report, attack = _fix_report(
        [
            row(design="user_level", bias_pct=163.0, false_positive_rate=1.0),
            row(design="cuped", bias_pct=3.0, power=0.95),
        ],
        designs=["user_level", "cuped"],
        baselines=[row(design="user_level"), row(design="cuped")],
        recommended="user_level",
    )
    assert suggest_fix_for_attack(report, attack) == NO_FIX_MESSAGE
    assert "past behavior" not in suggest_fix_for_attack(report, attack)

    # A design that actually holds is still suggested instead.
    report, attack = _fix_report(
        [
            row(design="user_level", bias_pct=163.0, false_positive_rate=1.0),
            row(design="cuped", bias_pct=3.0, power=0.95),
            row(design="geo", bias_pct=1.0, power=0.9),
        ],
        designs=["user_level", "cuped", "geo"],
        baselines=[row(design="user_level"), row(design="cuped"), row(design="geo")],
        recommended="user_level",
    )
    assert suggest_fix_for_attack(report, attack) == (
        "Use Split whole regions — it held against this attack"
    )


def _crash_table(verdicts):
    import pandas as pd

    return pd.DataFrame(
        [
            {"design": design, "problem": "spillover", "verdict": verdict}
            for design, verdict in verdicts.items()
        ]
    )


def test_fix_with_crash_table_prefers_a_survivor_that_holds_up():
    # Both alternatives survive the attack, but the crash test flags Split
    # people (spillover) and only Split whole regions holds up.
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=2.0),
            row(design="geo", bias_pct=1.0),
        ]
    )
    crash = _crash_table({
        "switchback": "works",
        "user_level": "breaks_at_smallest",
        "geo": "never_breaks",
    })
    assert suggest_fix_for_attack(report, attack, crash_table=crash) == (
        "Use Split whole regions — it held against this attack and holds up in "
        "the crash test"
    )
    assert suggest_fix_for_attack(
        report, attack, group_label="city", crash_table=crash
    ) == (
        "Use Split whole cities — it held against this attack and holds up in "
        "the crash test"
    )


def test_fix_with_crash_table_allows_non_breaking_verdicts():
    for verdict in ("works", "never_breaks", "underpowered", "not_applicable",
                    "needs_turns"):
        report, attack = _fix_report(
            [
                row(design="switchback", bias_pct=-30.0),
                row(design="user_level", bias_pct=2.0),
            ],
            designs=["switchback", "user_level"],
        )
        crash = _crash_table({"switchback": "works", "user_level": verdict})
        assert suggest_fix_for_attack(report, attack, crash_table=crash) == (
            "Use Split people — it held against this attack and holds up in the "
            "crash test"
        ), verdict


def test_fix_with_crash_table_is_honest_when_every_survivor_breaks_elsewhere():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=2.0),
            row(design="geo", bias_pct=1.0),
        ]
    )
    for verdict in ("breaks_at_smallest", "breaks_past", "cant_run"):
        crash = _crash_table({
            "switchback": "works",
            "user_level": verdict,
            "geo": "breaks_past",
        })
        assert suggest_fix_for_attack(report, attack, crash_table=crash) == (
            "Use Split people — it held against this attack, but it breaks "
            "elsewhere (see the crash test)"
        ), verdict


def test_fix_with_crash_table_keeps_honest_message_when_no_survivor():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=-25.0),
        ],
        designs=["switchback", "user_level"],
    )
    crash = _crash_table({"switchback": "works", "user_level": "never_breaks"})
    assert suggest_fix_for_attack(report, attack, crash_table=crash) == (
        "No design both holds up and has enough power to detect your effect"
    )


def test_fix_without_crash_table_keeps_the_old_behavior():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=2.0),
        ],
        designs=["switchback", "user_level"],
    )
    assert suggest_fix_for_attack(report, attack, crash_table=None) == (
        "Use Split people — it held against this attack"
    )


# ---------------------------------------------- degenerate and too noisy (#9, #26)
def test_degenerate_attack_with_zero_spread_is_couldnt_score():
    """#9: an attack that leaves the same estimate in every run (floating
    point zero spread, e.g. 1e-17) wiped out the signal — not a break."""
    for sd in (0.0, 1e-17):
        verdict = score_row(row(bias_pct=-100.0, sd_estimate=sd), row())
        assert verdict["verdict"] == COULDN_T_SCORE
        assert verdict["reason"] == "the attack wiped out the signal, check the attack"
        assert verdict["passes"] is False
    assert math.isnan(damage_score(row(bias_pct=-100.0, sd_estimate=1e-17), row()))


def test_large_but_valid_attack_still_broke():
    """#9: a huge attack with a normal spread is still a break, not degenerate."""
    verdict = score_row(row(bias_pct=-60.0, sd_estimate=0.03), row())
    assert verdict["verdict"] == BROKE
    assert verdict["damage"] > 0


def test_held_becomes_too_noisy_when_the_design_cannot_detect_the_effect():
    """#26: under summary.POWER_FLOOR a held verdict means little; broke stays
    broke, and the floor is the crash test's own (0.5)."""
    weak = row(power=0.3)
    verdict = score_row(row(bias_pct=1.0), weak)
    assert verdict["verdict"] == TOO_NOISY
    assert verdict["reason"] == (
        "this design can't detect your effect, so passing means little"
    )
    assert verdict["passes"] is False
    # Broke stays broke even when the baseline is underpowered.
    assert score_row(row(bias_pct=-38.0), weak)["verdict"] == BROKE
    # A powered baseline keeps the plain held verdict.
    assert score_row(row(bias_pct=1.0), row(power=0.9))["verdict"] == HELD
    # The threshold is POWER_FLOOR (0.5), not a new number.
    assert score_row(row(bias_pct=1.0), row(power=0.49))["verdict"] == TOO_NOISY
    assert score_row(row(bias_pct=1.0), row(power=0.5))["verdict"] == HELD


# -------------------------------------------- valid design fixes only (#30)
def test_fix_skips_a_survivor_with_a_high_rated_crash_break():
    """#30: a design that survives the attack but has a "Breaks at the
    smallest amount" cell in a HIGH-rated crash column is not a fix."""
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="user_level", bias_pct=2.0),
            row(design="geo", bias_pct=1.0),
        ]
    )
    crash = _crash_table({
        "switchback": "works",
        "user_level": "never_breaks",
        "geo": "breaks_at_smallest",
    })
    high = {"spillover": {"level": "high", "why": "people share a pool"}}
    assert suggest_fix_for_attack(
        report, attack, crash_table=crash, risk_ratings=high
    ) == (
        "Use Split people — it held against this attack and holds up in the "
        "crash test"
    )


def test_fix_is_not_suggested_when_the_only_survivor_has_a_high_rated_break():
    report, attack = _fix_report(
        [
            row(design="switchback", bias_pct=-30.0),
            row(design="geo", bias_pct=1.0),
        ],
        designs=["switchback", "geo"],
    )
    crash = _crash_table({"switchback": "works", "geo": "breaks_at_smallest"})
    high = {"spillover": {"level": "high", "why": "people share a pool"}}
    assert suggest_fix_for_attack(
        report, attack, crash_table=crash, risk_ratings=high
    ) == NO_FIX_MESSAGE
    # The same break in a medium-rated column is not a HIGH break: geo is
    # still suggested, with the honest breaks-elsewhere caveat.
    medium = {"spillover": {"level": "medium", "why": "maybe"}}
    assert suggest_fix_for_attack(
        report, attack, crash_table=crash, risk_ratings=medium
    ) == (
        "Use Split whole regions — it held against this attack, but it breaks "
        "elsewhere (see the crash test)"
    )


# ------------------------------------------------------ memory error display
@pytest.mark.parametrize(
    "note",
    [
        "MemoryError: Unable to allocate 14.9 MiB for an array with shape (1953125,)",
        "MemoryError: out of memory",
        "invalid: attack failed at its default intensity: MemoryError: oom",
        "MemoryError",
    ],
)
def test_memory_errors_never_show_raw_text_and_are_couldnt_score(note):
    from experiment_flight_sim.redteam_score import (
        MEMORY_ERROR_MESSAGE,
        friendly_note,
        is_memory_error,
    )

    assert is_memory_error(note) is True
    assert friendly_note(note) == MEMORY_ERROR_MESSAGE
    assert friendly_note(note) == "Couldn't run: the demo server ran out of memory"
    verdict = score_row(row(bias_pct=float("nan"), note=note), row())
    assert verdict["verdict"] == COULDN_T_SCORE
    assert verdict["reason"] == MEMORY_ERROR_MESSAGE
    assert "MemoryError" not in str(verdict)


@pytest.mark.parametrize(
    "note",
    [
        "",
        "ZeroDivisionError: division by zero",
        "geo needs at least 4 regions or groups (2 per side)",
        "not a memory problem",
    ],
)
def test_non_memory_notes_are_left_as_given(note):
    from experiment_flight_sim.redteam_score import friendly_note, is_memory_error

    assert is_memory_error(note) is False
    assert friendly_note(note) == note
