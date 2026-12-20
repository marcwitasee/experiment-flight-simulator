"""Offline tests for the results-page pieces (results_view.py, labels.py)."""

import re

import pandas as pd
import pytest

from experiment_flight_sim import RoutingLog
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.labels import design_small_print, design_title
from experiment_flight_sim.redteam import (
    AttackIdea,
    AttackResult,
    RedTeamReport,
    redteam_timings,
)
from experiment_flight_sim.results_view import (
    _COLORS,
    catch_rate_sentence,
    column_headers,
    crash_test_caption,
    crash_test_html,
    preregistration_markdown,
    question_summary,
    recommendation_html,
    redteam_headline,
    redteam_n_written,
    redteam_table_html,
    redteam_timing_html,
    review_note_html,
    risk_subtitle,
    step_bar_html,
    step_states,
)
from experiment_flight_sim.summary import crash_test_summary, guardrails

N_RUNS = 200


def grid_row(design, failure, power=0.9, bias_pct=0.0, fpr=0.05, cov=0.95):
    return {
        "design": design, "failure": failure, "n_runs": N_RUNS, "true_effect": 0.03,
        "mean_estimate": 0.03, "bias_pct": bias_pct, "false_positive_rate": fpr,
        "power": power, "ci_coverage": cov, "sd_estimate": 0.01, "runtime_s": 0.1,
        "note": "",
    }


def sweep_row(design, failure, intensity, bias_pct=0.0, fpr=0.05, cov=0.95):
    return {
        "design": design, "failure": failure, "param": "knob", "intensity": float(intensity),
        "bias_pct": bias_pct, "false_positive_rate": fpr, "power": 0.9,
        "ci_coverage": cov, "sd_estimate": 0.01, "true_effect": 0.03,
        "breaks": False, "reasons": [], "note": "",
    }


def _frames():
    grid = pd.DataFrame([
        grid_row("user_level", "none", power=0.95),
        grid_row("switchback", "none", power=0.88),
    ])
    sweeps = pd.DataFrame([
        sweep_row("user_level", "spillover", 0.05, -30.0),
        sweep_row("user_level", "spillover", 0.5, -60.0),
        sweep_row("switchback", "spillover", 0.05, 0.0),
        sweep_row("switchback", "spillover", 0.5, 0.0),
        sweep_row("user_level", "carryover", 0.25, 0.0),
        sweep_row("user_level", "carryover", 0.75, 0.0),
        sweep_row("switchback", "carryover", 0.25, 0.0),
        sweep_row("switchback", "carryover", 0.5, -60.0, cov=0.06),
        sweep_row("switchback", "carryover", 0.75, -70.0, cov=0.06),
        sweep_row("user_level", "peeking", 7, 0.0, 0.145),
    ])
    return grid, sweeps


def _summary():
    grid, sweeps = _frames()
    return crash_test_summary(grid, sweeps, N_RUNS, best_block_days=7)


# --------------------------------------------------------------------- labels
def test_design_titles_use_the_users_word_for_groups():
    assert design_title("user_level", "city") == "Split people"
    assert design_title("switchback", "city") == "Take turns by city"
    assert design_title("switchback", "region") == "Take turns by region"
    assert design_title("switchback", "") == "Take turns by region"
    assert design_title("geo", "city") == "Split whole cities"
    assert design_title("geo", "store") == "Split whole stores"
    assert design_title("geo", "") == "Split whole regions"


def test_design_small_print():
    assert design_small_print("user_level") == "standard A/B test"
    assert design_small_print("switchback", 7) == "switchback, 7-day turns"
    assert design_small_print("switchback") == "switchback, turns of several days"
    assert design_small_print("geo") == "cluster test"
    assert design_small_print("cuped") == "CUPED, fewer people needed"


def test_column_headers_carry_case_subtitles():
    headers = column_headers(["shared_supply"])
    assert headers["none"] == ("If everything goes to plan", "the best case: no problems at all")
    assert headers["spillover"] == (
        "People influence each other", "people share couriers, inventory or capacity"
    )
    assert headers["carryover"][0] == "Effect lingers after switching"
    assert column_headers(["none"])["spillover"][1] == "you said nothing is shared"
    assert column_headers(["unknown"])["spillover"][1] == "you weren't sure what people share"
    assert column_headers(["social_ties"])["spillover"][1] == "friends and peers affect each other"
    assert column_headers(None)["spillover"][1] == "people can affect each other"


def test_risk_subtitle_format():
    assert risk_subtitle({"level": "high", "why": "riders share drivers"}) == (
        "riders share drivers · likely HIGH for you"
    )
    assert risk_subtitle({"level": "medium", "why": "weekly checks."}) == (
        "weekly checks · likely MEDIUM for you"
    )
    assert risk_subtitle({"level": "low", "why": ""}) == "likely LOW for you"
    assert risk_subtitle({"level": "none", "why": ""}) == "likely NONE for you"
    assert risk_subtitle(None) == ""


def test_column_headers_prefer_risk_ratings_over_facts():
    ratings = {
        "spillover": {"level": "high", "why": "riders share drivers"},
        "carryover": {"level": "medium", "why": ""},
    }
    headers = column_headers(["shared_supply"], ratings)
    assert headers["spillover"][1] == "riders share drivers · likely HIGH for you"
    assert headers["carryover"][1] == "likely MEDIUM for you"
    assert headers["none"][1] == "the best case: no problems at all"


# ----------------------------------------------------------------- crash test
def test_crash_test_html_has_verdict_colours_fixes_and_legend():
    table = _summary()
    _, sweeps = _frames()
    guards = guardrails(dict(SIMULATION_DEFAULTS), sweeps, N_RUNS)
    html = crash_test_html(table, guards, group_label="city", interference=["shared_supply"])

    assert 'class="crash-test"' in html
    assert "Split people" in html and "standard A/B test" in html
    assert "Take turns by city" in html
    assert "people share couriers, inventory or capacity" in html
    # user_level spillover breaks at the smallest amount -> red, with the fix.
    assert 'class="crash-cell red"' in html
    assert "Breaks at the smallest amount" in html
    assert "even 5% leaking makes it misleading" in html
    # Only switchback was simulated here (no geo), so the fix names only it.
    assert "<b>Fix:</b> take turns by region (switchback)" in html
    assert "split whole regions" not in html
    # switchback spillover never breaks -> green.
    assert 'class="crash-cell green"' in html
    assert "Never breaks" in html
    # switchback carryover breaks only past 50% -> amber with the 7-day fix.
    assert 'class="crash-cell amber"' in html
    assert "Breaks past 50%" in html
    assert "<b>Fix:</b> switch every 7 days and skip the first day of each turn" in html
    # user_level never switches arms -> carryover doesn't apply (grey, neutral icon).
    assert 'class="crash-cell grey"' in html
    assert "➖ Doesn't apply" in html
    assert (
        "everyone stays in the same group for the whole test, so a lingering "
        "effect cannot cross between groups" in html
    )
    # works cell carries the power sentence.
    assert "Works" in html
    assert "catches a real effect of your size 95 times out of 100" in html
    # guardrail cards instead of columns.
    assert 'class="guardrail-card peeking"' in html
    assert 'class="guardrail-card srm"' in html
    assert "Stopping early when it looks good — affects every design the same way" in html
    assert "Some people never get the change — affects every design the same way" in html
    assert "1 in 7" in html  # 1/0.145 rounded
    # legend
    assert "How to read each box" in html
    assert "Never breaks / Works" in html
    assert "Breaks past a point" in html
    assert "Breaks at the smallest amount" in html


def test_crash_test_html_shows_risk_ratings_in_columns_and_cards():
    table = _summary()
    _, sweeps = _frames()
    guards = guardrails(dict(SIMULATION_DEFAULTS), sweeps, N_RUNS)
    ratings = {
        "spillover": {"level": "high", "why": "riders share drivers"},
        "peeking": {"level": "medium", "why": "you said: once a week"},
        "carryover": {"level": "low", "why": ""},
        "srm": {"level": "high", "why": "old app versions"},
    }
    html = crash_test_html(
        table, guards, group_label="city", interference=["shared_supply"],
        risk_ratings=ratings,
    )
    assert "riders share drivers · likely HIGH for you" in html
    assert "likely LOW for you" in html
    assert "you said: once a week · likely MEDIUM for you" in html
    assert "old app versions · likely HIGH for you" in html
    # The facts subtitle is replaced by the rating when a rating exists.
    assert "people share couriers, inventory or capacity" not in html


def test_crash_test_html_renders_the_srm_message_for_the_rating():
    table = _summary()
    _, sweeps = _frames()
    ratings = {"srm": {"level": "low", "why": "the app is on one platform"}}
    guards = guardrails(
        dict(SIMULATION_DEFAULTS), sweeps, N_RUNS, risk_ratings=ratings
    )
    html = crash_test_html(table, guards, risk_ratings=ratings)
    assert "Sample ratio mismatch is unlikely here" in html
    assert "160%" not in html
    # The rating subtitle line is still rendered under the card.
    assert "the app is on one platform · likely LOW for you" in html


def test_srm_guardrail_card_colour_follows_the_risk_rating():
    """#4: high -> red ❌, medium -> amber ⚠️, low/none -> grey ℹ️, same text."""
    table = _summary()
    _, sweeps = _frames()
    text_by_level = {}
    for level, colour, icon in (
        ("high", "red", "❌"),
        ("medium", "amber", "⚠️"),
        ("low", "grey", "ℹ️"),
        ("none", "grey", "ℹ️"),
    ):
        ratings = {"srm": {"level": level, "why": "old app versions"}}
        guards = guardrails(
            dict(SIMULATION_DEFAULTS), sweeps, N_RUNS, risk_ratings=ratings
        )
        html = crash_test_html(table, guards, risk_ratings=ratings)
        srm_card = html[html.index('class="guardrail-card srm"') :]
        srm_card = srm_card[: srm_card.index("</div></div>") + 12]
        assert f"background:{_COLORS[colour][0]}" in srm_card, level
        assert f"{icon} Some people never get the change" in srm_card, level
        text_by_level[level] = srm_card[srm_card.index("Sample ratio") :]
    # The rating changes the look, never the message for the same wording.
    high_msg = next(
        g["message"]
        for g in guardrails(
            dict(SIMULATION_DEFAULTS), sweeps, N_RUNS,
            risk_ratings={"srm": {"level": "high", "why": "old app versions"}},
        )
        if g["problem"] == "srm"
    )
    assert high_msg in text_by_level["high"]
    # Peeking stays amber ⚠️ whatever the SRM rating is.
    peeking_card = html[html.index('class="guardrail-card peeking"') :]
    assert "background:#fff0d1" in peeking_card[:200]
    assert "⚠️ Stopping early when it looks good" in peeking_card


def test_crash_test_html_escapes_text():
    table = _summary()
    table.loc[0, "detail"] = "<script>alert(1)</script>"
    html = crash_test_html(table, [], group_label="city")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_crash_test_caption_names_runs_per_step():
    assert "500 pretend experiments per step" in crash_test_caption(500)


# ------------------------------------------------------------- recommendation
def test_catch_rate_sentence_variants():
    assert catch_rate_sentence(
        {"verdict": "works", "detail": "catches a real effect of your size 88 times out of 100"}
    ) == "Catches a real effect of your size 88 times out of 100."
    assert "too small" in catch_rate_sentence({"verdict": "underpowered", "detail": "x"})
    assert catch_rate_sentence({"verdict": "cant_run", "detail": "x"}) == ""
    assert catch_rate_sentence(None) == ""


def test_recommendation_html_renders_the_structured_card():
    rec = {
        "title": "Take turns by city, switching every 7 days",
        "why": "Riders share drivers, so splitting people would show only about 67% "
        "of the real effect.",
        "do": ["fix the end date (day 28) in advance and don't stop early", "skip day 1"],
        "check": "the split of cities is close to 50/50",
    }
    html = recommendation_html(
        rec, "switchback", group_label="city", block_days=7,
        catch_sentence="Catches a real effect of your size 88 times out of 100.",
    )
    assert 'class="rec-card"' in html
    assert "✅ Take turns by city, switching every 7 days" in html
    assert "(switchback, 7-day turns)" in html
    assert (
        "show only about 67% of the real effect. "
        "Catches a real effect of your size 88 times out of 100." in html
    )
    # **bold** markers from the model become <b> tags; other HTML stays escaped.
    bold = recommendation_html(
        {**rec, "why": "Shows only **about 67%** of the real effect <script>."},
        "switchback", group_label="city",
    )
    assert "Shows only <b>about 67%</b> of the real effect &lt;script&gt;." in bold
    assert "<b>Do:</b> fix the end date (day 28) in advance and don't stop early" in html
    assert "<b>Do:</b> skip day 1" in html
    assert "<b>Check before trusting results:</b> the split of cities is close to 50/50." in html


def test_review_note_html_variants_are_small_and_plain():
    from experiment_flight_sim.recommend import ReviewResult

    assert review_note_html(None) == ""

    passed = review_note_html(ReviewResult("pass", [], None, "passed"))
    assert "Checked by a second model." in passed
    assert 'class="review-note"' in passed

    revised = review_note_html(
        ReviewResult("revise", ["missing the key number"], None, "revised")
    )
    assert "Checked by a second model." in revised
    assert "missing the key number" not in revised

    revised_no_issue = review_note_html(ReviewResult("revise", [], None, "revised"))
    assert "Checked by a second model." in revised_no_issue

    kept = review_note_html(
        ReviewResult("revise", ["wrong design"], None, "kept", reason="ValueError: x")
    )
    assert "Checked by a second model." in kept
    assert "wrong design" not in kept
    assert "kept" not in kept

    # A failed review call must not claim that a model checked the card.
    unavailable = review_note_html(
        ReviewResult("unavailable", [], None, "unavailable", reason="RuntimeError: x")
    )
    assert unavailable == ""

    # A disagreement still shows only the plain "checked" line.
    disagree = review_note_html(
        ReviewResult(
            "revise", ["a plain split would do"], None, "kept",
            disagreement="Second opinion disagrees: a plain split would do",
        )
    )
    assert "Checked by a second model." in disagree
    assert "Second opinion disagrees" not in disagree
    assert "a plain split would do" not in disagree
    assert 'class="review-note"' in disagree
    for html in (passed, revised, kept, disagree):
        assert "<script>" not in html
        assert "Second-opinion" not in html
        assert "Second opinion" not in html


# ------------------------------------------------------------------ step bar
def test_step_bar_marks_done_and_todo_steps():
    html = step_bar_html([True, True, True, True, False], simulated_experiments=8000)
    assert html.count('class="efs-step done"') == 4
    assert html.count('class="efs-step todo"') == 1
    assert "✓ 1 · Understand" in html
    assert "5 · Red team" in html
    assert "8,000 pretend experiments" in html


def test_step_states_marks_the_first_unfinished_step_active():
    def states(plan, sim, rec, redteam="todo"):
        return step_states(
            plan_done=plan, simulate_done=sim, recommend_done=rec, redteam=redteam
        )

    assert states(False, False, False) == [
        "done", "active", "todo", "todo", "todo"
    ]
    assert states(True, False, False) == ["done", "done", "active", "todo", "todo"]
    assert states(True, True, False) == ["done", "done", "done", "active", "todo"]
    assert states(True, True, True) == ["done", "done", "done", "done", "todo"]
    assert states(True, True, True, "active") == [
        "done", "done", "done", "done", "active"
    ]
    assert states(True, True, True, "done") == ["done"] * 5


def test_step_bar_marks_the_active_step():
    html = step_bar_html(["done", "active", "todo", "todo", "todo"])
    assert html.count('class="efs-step done"') == 1
    assert html.count('class="efs-step active"') == 1
    assert html.count('class="efs-step todo"') == 3
    assert 'aria-current="step"' in html
    assert "▶ 2 · Plan" in html
    # An unknown status falls back to todo rather than breaking the bar.
    assert step_bar_html([True, "nonsense", False, False, False]).count(
        'class="efs-step todo"'
    ) == 4


def test_question_summary_counts_followups():
    text = question_summary("We want to raise the delivery fee.", 2)
    assert text.startswith("“We want to raise the delivery fee.” → 2 follow-up questions answered")
    assert "settings confirmed" in text
    assert "no follow-up questions" in question_summary("Short question.", 0)
    assert "1 follow-up question answered" in question_summary("Q.", 1)


# ------------------------------------------------------------------ red team
def _attack_row(design, bias_pct, fpr=0.05, cov=0.95, power=0.9):
    return {
        "design": design, "bias_pct": bias_pct,
        "false_positive_rate": fpr, "ci_coverage": cov, "power": power,
    }


def _report():
    good = AttackIdea(
        "backlog",
        "Driver backlog lasts longer than a turn",
        "Couriers get slower as the backlog grows.",
        "backlog_days",
        0.3,
        "b",
        how_to_detect="Check whether treated orders fall as the backlog grows.",
    )
    bad = AttackIdea("outage", "Regional outage", "m", "outage", 0.2, "b")
    rows_break = [
        _attack_row("user_level", 2.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    return RedTeamReport(
        status="ok",
        recommended_design="switchback",
        designs=["user_level", "switchback"],
        ideas=[good, bad],
        attacks=[
            AttackResult(good, "valid", attempts=1, rows=rows_break),
            AttackResult(
                bad, "rejected", attempts=3,
                error="moves_results: the attack does not change bias at its default intensity",
            ),
        ],
        n_runs=100,
        timings={"invent": 6.1, "write": 3.4, "check": 1.1, "score": 9.8, "total": 21.5},
    )


def test_redteam_headline_counts_invented_passed_and_broke():
    assert redteam_headline(_report()) == (
        "2 attacks invented · 1 passed our validity check · 1 blind spot found: "
        "things to monitor during your test (1 of them has a better design)"
    )


def test_redteam_headline_drops_the_better_design_clause_when_none_exists():
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", -20.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    assert redteam_headline(report) == (
        "1 attacks invented · 1 passed our validity check · 1 blind spot found: "
        "things to monitor during your test"
    )


def test_redteam_table_html_verdict_reason_and_rejected_row():
    html = redteam_table_html(_report())
    assert 'class="redteam-table"' in html
    assert "What could go wrong" in html
    assert "What it did to the recommended design" in html
    assert "Driver backlog lasts longer than a turn" in html
    # switchback, -12% bias and 90% coverage: broke on bias and coverage.
    assert "Broke: underestimates the lift by about 12% (bias)" in html
    # The alternative design (user_level) held against this attack, so the
    # note suggests switching to it instead of a placeholder.
    assert "❌ Use Split people — it held against this attack" in html
    assert "no fix suggested yet" not in html
    # rejected row is greyed and carries a plain reason
    assert 'class="attack-rejected"' in html
    assert "“Regional outage”" in html
    assert "rejected: didn't change the result" in html
    # Plain words first; the formal term appears only in parentheses.
    plain_text = re.sub(r"\([^)]*\)", "", html.lower())
    for jargon in ("bias", "fpr", "coverage"):
        assert jargon not in plain_text


def test_redteam_table_marks_a_holding_attack():
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 0.5),
        _attack_row("switchback", -2.0),
    ]
    html = redteam_table_html(report)
    assert "Held up" in html  # switchback, -2% bias
    assert "✅ —" in html
    assert "0 blind spots found: things to monitor during your test" in redteam_headline(
        report
    )


def test_redteam_table_says_when_no_design_held():
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", -20.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    html = redteam_table_html(report)
    # No valid replacement design: amber watch-for note, not a red X (#16/#21).
    assert (
        "⚠️ No design avoids this. Watch for it: Check whether treated orders "
        "fall as the backlog grows." in html
    )
    assert "❌" not in html
    assert "no fix suggested yet" not in html


def test_redteam_table_skips_an_underpowered_fix():
    # The alternative held against the attack but is too weak to detect the
    # effect: the note must not suggest switching to it.
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 1.0, power=0.5),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    html = redteam_table_html(report)
    assert (
        "⚠️ No design avoids this. Watch for it: Check whether treated orders "
        "fall as the backlog grows." in html
    )
    assert "Use Split people" not in html
    assert "❌" not in html


def test_redteam_table_high_rated_crash_break_blocks_the_fix():
    """#30: an alternative that survives the attack but has a HIGH-rated
    crash-test break is not suggested — the row shows the amber note."""
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 1.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    crash = _crash_table({
        "switchback": "works",
        "user_level": "breaks_at_smallest",
    })
    high = {"spillover": {"level": "high", "why": "people share a pool"}}
    html = redteam_table_html(report, crash_table=crash, risk_ratings=high)
    assert "Use Split people" not in html
    assert (
        "⚠️ No design avoids this. Watch for it: Check whether treated "
        "orders fall as the backlog grows." in html
    )
    assert "❌" not in html
    # A medium rating is not a HIGH break: the fix is suggested again.
    medium = {"spillover": {"level": "medium", "why": "maybe"}}
    html = redteam_table_html(report, crash_table=crash, risk_ratings=medium)
    assert (
        "❌ Use Split people — it held against this attack, but it breaks "
        "elsewhere (see the crash test)" in html
    )


def test_redteam_table_shows_procedure_fix_with_the_watch_note():
    report = _report()
    idea = AttackIdea(
        "backlog",
        "Driver backlog lasts longer than a turn",
        "Couriers get slower as the backlog grows.",
        "backlog_days",
        0.3,
        "b",
        how_to_detect="Check whether treated orders fall as the backlog grows.",
        procedure_fix="Balance the switch schedule across days.",
    )
    report.attacks = [
        AttackResult(
            idea,
            "valid",
            attempts=1,
            rows=[
                _attack_row("user_level", -20.0),
                _attack_row("switchback", -12.0, cov=0.9),
            ],
        )
    ]
    html = redteam_table_html(report)
    assert (
        "⚠️ No design avoids this. Watch for it: Check whether treated orders "
        "fall as the backlog grows. Procedure fix: Balance the switch schedule "
        "across days." in html
    )


def test_redteam_table_has_the_strength_caveat_under_it():
    html = redteam_table_html(_report())
    assert html.rstrip().endswith("</div>")
    assert (
        "Attacks choose their own strength, so they show what kind of thing can "
        "go wrong, not how likely it is." in html
    )
    assert html.index("</table>") < html.index("Attacks choose their own strength")


def test_redteam_table_marks_held_as_too_noisy_when_the_design_is_underpowered():
    """#26: passing means little when the design can't detect the effect."""
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 0.5),
        _attack_row("switchback", -2.0),
    ]
    report.baseline_rows = [
        {
            "design": "switchback", "bias_pct": 0.0,
            "false_positive_rate": 0.05, "ci_coverage": 0.95, "power": 0.3,
        }
    ]
    html = redteam_table_html(report)
    assert (
        "Too noisy to tell: this design can't detect your effect, so passing "
        "means little" in html
    )
    assert "⚠️ —" in html
    assert "Held up" not in html


def test_redteam_table_uses_group_label_in_the_fix():
    report = _report()
    report.designs = ["geo", "switchback"]
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("geo", 1.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    html = redteam_table_html(report, group_label="city")
    assert "❌ Use Split whole cities — it held against this attack" in html


def _crash_table(verdicts):
    return pd.DataFrame([
        {"design": design, "problem": "spillover", "verdict": verdict}
        for design, verdict in verdicts.items()
    ])


def test_redteam_table_with_crash_table_prefers_a_healthy_survivor():
    report = _report()
    report.designs = ["user_level", "geo", "switchback"]
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 1.0),
        _attack_row("geo", 1.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    crash = _crash_table({
        "switchback": "works",
        "user_level": "breaks_at_smallest",
        "geo": "never_breaks",
    })
    html = redteam_table_html(report, crash_table=crash)
    assert (
        "❌ Use Split whole regions — it held against this attack and holds up "
        "in the crash test" in html
    )
    assert "Use Split people" not in html


def test_redteam_table_with_crash_table_caves_when_all_survivors_break_elsewhere():
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 1.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    crash = _crash_table({
        "switchback": "works",
        "user_level": "breaks_at_smallest",
    })
    html = redteam_table_html(report, crash_table=crash)
    assert (
        "❌ Use Split people — it held against this attack, but it breaks "
        "elsewhere (see the crash test)" in html
    )
    assert "holds up in the crash test" not in html


def test_redteam_table_without_crash_table_keeps_the_old_suggestion():
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 1.0),
        _attack_row("switchback", -12.0, cov=0.9),
    ]
    html = redteam_table_html(report)
    assert "❌ Use Split people — it held against this attack" in html
    assert "crash test" not in html


def test_redteam_table_memory_error_shows_friendly_message_not_raw_text():
    report = _report()
    report.attacks = [report.attacks[0]]
    report.attacks[0].rows = [
        _attack_row("user_level", 1.0),
        {
            "design": "switchback", "bias_pct": float("nan"),
            "false_positive_rate": float("nan"), "ci_coverage": float("nan"),
            "note": "MemoryError: unable to allocate array",
        },
    ]
    html = redteam_table_html(report)
    assert "Couldn't score: Couldn't run: the demo server ran out of memory" in html
    assert "MemoryError" not in html
    assert "check the attack's code" not in html
    assert "Use Split people" not in html


def test_redteam_timing_html_rows_and_total():
    html = redteam_timing_html(
        {
            "invent": 6.1, "write": 3.4, "check": 1.1,
            "score": 9.8, "total": 21.5, "sequential": 70.2,
        },
        6,
    )
    assert "How the AI did this (Fireworks Nexus routing)" in html
    # #14: no served model known -> the neutral label; #8: no speed comparison.
    assert "Invent attacks · proposal model" in html and "6.1 s" in html
    assert "strong model" not in html
    assert "Write 6 simulations · fast models, in parallel" in html and "3.4 s" in html
    assert "Validity check + retry" in html and "1.1 s" in html
    assert "Run attacks against all designs" in html and "9.8 s" in html
    assert "21.5 s" in html
    assert "one model, one at a time" not in html and "vs ~" not in html
    assert "70 s" not in html and "70.2" not in html


def test_redteam_timing_html_names_the_served_proposal_model():
    """#14: the first row shows the model the routing log says actually ran."""
    timings = {"invent": 6.1, "write": 3.4, "check": 1.1, "score": 9.8, "total": 21.5}
    served = redteam_timing_html(timings, 6, proposal_model="deepseek-v4p1-flash")
    assert "Invent attacks · deepseek-v4p1-flash" in served
    assert "strong model" not in served and "proposal model" not in served
    # "auto" is Nexus's placeholder, not a model name.
    placeholder = redteam_timing_html(timings, 6, proposal_model="auto")
    assert "Invent attacks · proposal model" in placeholder


def test_proposal_model_reads_the_routing_log():
    from experiment_flight_sim.redteam import proposal_model

    log = RoutingLog()
    log.record("Red team: propose", "auto", 1.0)
    assert proposal_model(log) is None
    log.record("Red team: propose", "served-strong", 3.0)
    log.record("Red team: write backlog", "fast-a", 2.0)
    assert proposal_model(log) == "served-strong"
    assert proposal_model(None) is None


def test_redteam_timings_fall_back_to_the_routing_log():
    report = _report()
    report.timings = {}
    log = RoutingLog()
    log.record("Red team: propose", "strong", 3.0)
    log.record("Red team: write backlog", "fast-a", 2.0)
    log.record("Red team: write outage", "fast-b", 1.0)
    log.record("Red team: retry outage", "fast-b", 1.2)
    timings = redteam_timings(report, log)
    assert timings["invent"] == pytest.approx(3.0)
    assert timings["write"] == pytest.approx(4.2)
    assert "sequential" not in timings
    assert timings["total"] == pytest.approx(7.2)
    assert redteam_n_written(log, report) == 2  # one per attack


def test_redteam_n_written_defaults_to_attack_count():
    assert redteam_n_written(None, _report()) == 2


# ----------------------------------------------------------- pre-registration
def test_preregistration_markdown_has_setup_design_and_checks():
    context = {
        "business_type": "food delivery",
        "change": "raise delivery fee by $0.50",
        "metric": "orders per customer",
        "metric_unit": "orders per week",
        "baseline": 0.8,
        "baseline_period": "week",
        "minimum_effect_pct": 3.0,
        "duration_days": 28,
        "n_users": 50000,
        "n_groups": 20,
        "group_label": "city",
        "interference": ["shared_supply"],
    }
    rec = {
        "design": "switchback",
        "title": "Take turns by city, switching every 7 days",
        "why": "Riders share drivers.",
        "do": ["fix the end date in advance"],
        "check": "the split of cities is close to 50/50",
    }
    text = preregistration_markdown(context, rec, ["user_level", "switchback"], best_block_days=7)
    assert text.startswith("# Pre-registration")
    assert "raise delivery fee by $0.50" in text
    assert (
        "Chosen design: Take turns by city, switching every 7 days "
        "(switchback, 7-day turns)" in text
    )
    assert "Turn length: 7 days" in text
    assert "- Do: fix the end date in advance" in text
    assert "Check before trusting results: the split of cities is close to 50/50" in text
    assert "Split people (standard A/B test)" in text
    assert "Take turns by city (switchback, turns of several days)" in text
    # What is shared is plain words, not the raw intake code.
    assert "What is shared: people share couriers, inventory or capacity" in text
    assert "shared_supply" not in text


def test_preregistration_formats_whole_number_settings_as_integers():
    context = {
        "business_type": "food delivery",
        "change": "raise delivery fee",
        "metric": "orders",
        "metric_unit": "orders per week",
        "baseline": 0.8,
        "baseline_period": "week",
        "minimum_effect_pct": 3.0,
        "duration_days": 28.0,
        "n_users": 50000.0,
        "n_groups": 20.0,
        "group_label": "city",
        "interference": ["shared_supply"],
    }
    rec = {
        "design": "switchback",
        "title": "Take turns by city, switching every 7 days",
        "why": "Riders share drivers.",
        "do": ["fix the end date in advance"],
        "check": "the split of city-days is close to 50/50",
    }
    text = preregistration_markdown(
        context, rec, ["user_level", "switchback"], best_block_days=7
    )
    assert "- Duration: 28 days" in text
    assert "- People in the test: 50000" in text
    assert "- Groups: 20 city" in text
    assert "- Smallest lift worth detecting: 3%" in text
    assert "28.0" not in text and "50000.0" not in text and "20.0" not in text
