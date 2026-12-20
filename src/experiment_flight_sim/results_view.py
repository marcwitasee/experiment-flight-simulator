"""HTML and plain-text pieces of the results page (docs/plain-language.md).

Pure functions only: they turn the crash-test summary, guardrails,
recommendation and red-team report into HTML strings the Streamlit page shows
with ``st.markdown(..., unsafe_allow_html=True)``. No Streamlit imports, so
the wording and colours are unit-tested offline.

Wording rules: docs/plain-language.md §6 (recommendation card) and §7
(break-even crash test). Colours are light pastels with dark text so they read
on both the light and the dark Streamlit theme.
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

from experiment_flight_sim.labels import (
    PROBLEM_TITLES,
    design_small_print,
    design_title,
    format_setting,
)
from experiment_flight_sim.recommend import ReviewResult
from experiment_flight_sim.redteam import (
    NO_FIX_MESSAGE,
    RedTeamReport,
    no_fix_note,
    suggest_fix_for_attack,
)
from experiment_flight_sim.redteam_score import (
    BROKE,
    COULDN_T_SCORE,
    HELD,
    MEMORY_ERROR_MESSAGE,
    TOO_NOISY,
    is_memory_error,
    score_row,
)

# Shown directly under the red team table (#20): attacks pick their own
# strength, so the table is about the kind of failure, never its odds.
RED_TEAM_CAVEAT = (
    "Attacks choose their own strength, so they show what kind of thing can "
    "go wrong, not how likely it is."
)

# verdict -> colour key (same pastel family as the old matrix)
_VERDICT_COLOR: dict[str, str] = {
    "works": "green",
    "never_breaks": "green",
    "underpowered": "amber",
    "breaks_past": "amber",
    "needs_turns": "amber",
    "breaks_at_smallest": "red",
    "cant_run": "red",
    "not_applicable": "grey",
}
_COLORS: dict[str, tuple[str, str, str]] = {
    # (background, text, border)
    "green": ("#dcf5e3", "#145a2a", "#8fd4a4"),
    "amber": ("#fff0d1", "#7a4a00", "#e6c06b"),
    "red": ("#fde2e1", "#8a1c1c", "#e3a5a0"),
    "grey": ("#e9e9e9", "#555555", "#c4c4c4"),
}
_PROBLEM_COLUMNS: tuple[str, ...] = ("none", "spillover", "carryover")

STEPS: tuple[tuple[str, str], ...] = (
    ("Understand", "question → settings"),
    ("Plan", "what could go wrong"),
    ("Simulate", "pretend experiments"),
    ("Recommend", "pick the safest design"),
    ("Red team", "try to break it"),
)


def _esc(text: object) -> str:
    return html.escape(str(text), quote=False)


def _rich(text: object) -> str:
    """Escape, then turn the model's **bold** markers into <b> tags."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(text))


# ------------------------------------------------------------------ step bar
_STEP_STYLES: dict[str, tuple[str, str, str, str]] = {
    # status -> (background, text, border, mark)
    "done": ("#e8eefc", "#1f3a8a", "#b9c9f2", "✓ "),
    "active": ("#dbe6ff", "#12307a", "#4f6fd8", "▶ "),
    "todo": ("#f1f1f1", "#666666", "#d6d6d6", ""),
}


def _step_status(value: bool | str) -> str:
    """Normalise a step entry: True/False or 'done'/'active'/'todo'."""
    if isinstance(value, bool):
        return "done" if value else "todo"
    return value if value in _STEP_STYLES else "todo"


def step_states(
    *, plan_done: bool, simulate_done: bool, recommend_done: bool, redteam: str
) -> list[str]:
    """Status of the five progress steps: done, active (running now) or todo.

    The first unfinished step is the one running now; everything after it is
    still to do. In the results stage step 1 (Understand, the intake) is
    always done. The red team is user-triggered, so its state is passed in
    ("todo" until the button is clicked, "active" while it runs, "done" after).
    """
    states = ["done"]
    for done in (plan_done, simulate_done, recommend_done):
        if done:
            states.append("done")
        else:
            states.append("active")
            states.extend(["todo"] * (5 - len(states)))
            return states
    states.append(redteam)
    return states


def step_bar_html(
    steps: Sequence[bool | str], simulated_experiments: int = 0
) -> str:
    """The 5-step progress bar.

    ``steps`` has one entry per step: ``True``/``"done"`` (ticked, blue),
    ``"active"`` (the step running now, highlighted with a play mark) or
    ``False``/``"todo"`` (grey). The page re-renders the bar into a placeholder
    as each stage starts and finishes, so it shows progress while the long
    steps run.
    """
    cells: list[str] = []
    for index, ((title, subtitle), raw) in enumerate(
        zip(STEPS, steps, strict=True), start=1
    ):
        status = _step_status(raw)
        bg, fg, border, mark = _STEP_STYLES[status]
        shown_sub = subtitle
        if index == 3 and simulated_experiments:
            shown_sub = f"{simulated_experiments:,} pretend experiments"
        current = ' aria-current="step"' if status == "active" else ""
        cells.append(
            f'<div class="efs-step {status}"{current} style="flex:1;'
            f'min-width:120px;background:{bg};color:{fg};'
            f'border:{"2px" if status == "active" else "1px"} solid {border};'
            'border-radius:8px;padding:8px 12px;">'
            f'<div style="font-weight:600;font-size:0.9rem;">{mark}{index} · {_esc(title)}</div>'
            f'<div style="font-size:0.78rem;opacity:0.85;">{_esc(shown_sub)}</div></div>'
        )
    return (
        '<div class="efs-steps" style="display:flex;gap:8px;flex-wrap:wrap;'
        'margin:6px 0 14px 0;">' + "".join(cells) + "</div>"
    )


def question_summary(first_message: str, followups: int) -> str:
    """'<first question>' -> N follow-up questions answered · settings confirmed."""
    question = " ".join(str(first_message).split())
    if len(question) > 140:
        question = question[:137].rstrip() + "…"
    if followups <= 0:
        asked = "no follow-up questions"
    elif followups == 1:
        asked = "1 follow-up question answered"
    else:
        asked = f"{followups} follow-up questions answered"
    return f"“{question}” → {asked} · settings confirmed"


# --------------------------------------------------------------- crash test
def _interference_subtitle(interference: Any) -> str:
    raw = interference
    if isinstance(raw, str):
        raw = [raw]
    values = [str(v) for v in (raw or [])]
    if not values:
        return "people can affect each other"
    if "unknown" in values:
        return "you weren't sure what people share"
    if all(v == "none" for v in values):
        return "you said nothing is shared"
    phrases = {
        "shared_supply": "people share couriers, inventory or capacity",
        "social_ties": "friends and peers affect each other",
        "shared_account": "people share team accounts",
        "shared_location": "people in the same place affect each other",
    }
    parts = [phrases[v] for v in values if v in phrases]
    return parts[0] if parts else "people can affect each other"


_LEVEL_WORDS: dict[str, str] = {
    "none": "NONE",
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
}


def risk_subtitle(rating: Mapping[str, Any] | None) -> str:
    """'<why> · likely HIGH for you' from an intake risk rating (plain-language.md §7).

    If the rating has no phrase, just 'likely LOW for you'. Empty when no
    rating is given.
    """
    if not rating:
        return ""
    level = str(rating.get("level") or "low").lower()
    word = f"likely {_LEVEL_WORDS.get(level, level.upper())} for you"
    why = str(rating.get("why") or "").strip().rstrip(".")
    return f"{why} · {word}" if why else word


def column_headers(
    interference: Any = None,
    risk_ratings: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, tuple[str, str]]:
    """Column heading and case-specific subtitle for each crash-test problem.

    The subtitle prefers the intake's risk rating for this user ("<why> ·
    likely HIGH for you"); without a rating it falls back to the facts.
    """
    ratings = risk_ratings or {}
    spillover_sub = risk_subtitle(ratings.get("spillover")) or _interference_subtitle(
        interference
    )
    carryover_sub = risk_subtitle(ratings.get("carryover")) or (
        "habits can carry over from one period to the next"
    )
    return {
        "none": (PROBLEM_TITLES["none"], "the best case: no problems at all"),
        "spillover": (PROBLEM_TITLES["spillover"], spillover_sub),
        "carryover": (PROBLEM_TITLES["carryover"], carryover_sub),
    }


def crash_test_html(
    table: pd.DataFrame,
    guardrails: Sequence[Mapping[str, Any]],
    group_label: str = "",
    interference: Any = None,
    n_runs: int = 200,
    risk_ratings: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    """Break-even grid (design x problem) + guardrail cards + legend, as HTML."""
    headers = column_headers(interference, risk_ratings)
    head_cells = "".join(
        '<th style="text-align:center;padding:6px 8px;font-weight:600;color:inherit;">'
        f"<div>{_esc(headers[problem][0])}</div>"
        '<div style="font-weight:400;font-size:0.78rem;opacity:0.75;">'
        f"{_esc(headers[problem][1])}</div></th>"
        for problem in _PROBLEM_COLUMNS
    )
    body: list[str] = []
    designs = list(table["design"].drop_duplicates()) if not table.empty else []
    for design in designs:
        cells: list[str] = []
        for problem in _PROBLEM_COLUMNS:
            match = table[(table["design"] == design) & (table["problem"] == problem)]
            if match.empty:
                continue
            row = match.iloc[0]
            color = _COLORS[_VERDICT_COLOR.get(str(row["verdict"]), "grey")]
            fix_html = (
                f'<div style="font-size:0.82rem;margin-top:4px;">'
                f"<b>Fix:</b> {_esc(row['fix'])}</div>"
                if str(row.get("fix") or "").strip()
                else ""
            )
            cells.append(
                f'<td class="crash-cell {_VERDICT_COLOR.get(str(row["verdict"]), "grey")}" '
                f'style="background:{color[0]};color:{color[1]};border:1px solid {color[2]};'
                "border-radius:8px;padding:10px 12px;text-align:center;vertical-align:middle;"
                'width:28%;">'
                f'<div style="font-weight:600;">{_esc(row["icon"])} {_esc(row["headline"])}</div>'
                f'<div style="font-size:0.85rem;margin-top:2px;">{_esc(row["detail"])}</div>'
                f"{fix_html}</td>"
            )
        label = (
            f'<th style="text-align:left;padding:6px 8px;color:inherit;font-weight:600;'
            f'width:16%;"><div>{_esc(design_title(design, group_label))}</div>'
            '<div style="font-weight:400;font-size:0.78rem;opacity:0.75;">'
            f"{_esc(design_small_print(design))}</div></th>"
        )
        body.append(f"<tr>{label}{''.join(cells)}</tr>")
    grid = (
        '<table class="crash-test" style="width:100%;border-collapse:separate;'
        'border-spacing:6px;color:inherit;margin-bottom:4px;">'
        f"<thead><tr><th></th>{head_cells}</tr></thead>"
        "<tbody>" + "".join(body) + "</tbody></table>"
    )
    return (
        grid
        + guardrail_cards_html(guardrails, risk_ratings)
        + crash_legend_html()
    )


# SRM guardrail card style by the intake's risk rating (#4): the message text
# is the same, only the colour and icon soften with the rating.
_SRM_RATING_STYLE: dict[str, tuple[str, str]] = {
    "high": ("red", "❌"),
    "medium": ("amber", "⚠️"),
    "low": ("grey", "ℹ️"),
    "none": ("grey", "ℹ️"),
}


def guardrail_cards_html(
    guardrails: Sequence[Mapping[str, Any]],
    risk_ratings: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    """Peeking and SRM guardrail cards under the grid (not columns)."""
    ratings = risk_ratings or {}
    cards: list[str] = []
    for item in guardrails:
        problem = str(item.get("problem", ""))
        if problem == "srm":
            level = str((ratings.get("srm") or {}).get("level") or "medium").strip().lower()
            color_key, icon = _SRM_RATING_STYLE.get(level, ("amber", "⚠️"))
        else:
            color_key, icon = "amber", "⚠️"
        color = _COLORS[color_key]
        rating_line = risk_subtitle(ratings.get(problem))
        rating_html = (
            f'<div style="font-size:0.85rem;margin-top:2px;">{_esc(rating_line)}</div>'
            if rating_line
            else ""
        )
        fixes = "".join(
            f'<li style="margin-left:18px;">{_esc(fix)}</li>'
            for fix in (item.get("fixes") or [])
        )
        cards.append(
            f'<div class="guardrail-card {problem}" style="background:{color[0]};'
            f"color:{color[1]};border:1px solid {color[2]};border-radius:8px;"
            'padding:12px 16px;margin:8px 0;">'
            f'<div style="font-weight:600;font-size:1rem;">{icon} '
            f'{_esc(item.get("title", ""))} — affects every design the same way</div>'
            f"{rating_html}"
            f'<div style="font-size:0.9rem;margin-top:4px;">{_esc(item.get("message", ""))}</div>'
            f'<ul style="margin:6px 0 0 0;padding:0;font-size:0.9rem;">{fixes}</ul></div>'
        )
    return "".join(cards)


LEGEND: tuple[tuple[str, str, str, str], ...] = (
    (
        "green",
        "✅ Never breaks / Works",
        "Stays trustworthy across everything we tested.",
    ),
    (
        "amber",
        "⚠️ Breaks past a point",
        "Trustworthy only below the point shown. Follow the fix.",
    ),
    (
        "red",
        "❌ Breaks at the smallest amount",
        "Any amount of this problem makes it misleading. Avoid it if the problem can happen.",
    ),
)


def crash_legend_html() -> str:
    """"How to read each box": three coloured cards under the grid."""
    cards = "".join(
        f'<div class="legend-card {color}" style="flex:1;min-width:180px;background:{bg};'
        f"color:{fg};border:1px solid {border};border-radius:8px;padding:10px 12px;\">"
        f'<div style="font-weight:600;">{_esc(title)}</div>'
        f'<div style="font-size:0.85rem;margin-top:2px;">{_esc(text)}</div></div>'
        for color, title, text in LEGEND
        for bg, fg, border in [_COLORS[color]]
    )
    return (
        '<div style="margin-top:10px;"><div style="font-weight:600;margin-bottom:4px;">'
        "How to read each box</div>"
        '<div class="crash-legend" style="display:flex;gap:8px;flex-wrap:wrap;">'
        f"{cards}</div></div>"
    )


def crash_test_caption(n_runs: int) -> str:
    return (
        "For each problem, we turned it up step by step "
        f"({n_runs} pretend experiments per step) and found the point where the "
        "design stops giving a trustworthy answer."
    )


# ------------------------------------------------------------ recommendation
def catch_rate_sentence(none_row: Mapping[str, Any] | None) -> str:
    """The catch-rate sentence from the crash test's 'everything goes to plan' cell."""
    if none_row is None:
        return ""
    verdict = str(none_row.get("verdict", ""))
    detail = str(none_row.get("detail", ""))
    if verdict == "works" and detail:
        return detail[0].upper() + detail[1:] + "."
    if verdict == "underpowered":
        return "It is too small to reliably catch an effect of your size."
    if verdict == "cant_run":
        return ""
    return ""


def recommendation_html(
    rec: Mapping[str, Any], design: str, group_label: str = "",
    block_days: int | None = None, catch_sentence: str = "",
) -> str:
    """The green 'Our recommendation' card (docs/plain-language.md §6)."""
    bg, fg, border = "#e9f7ee", "#14532d", "#2e9e5b"
    small = design_small_print(design, block_days)
    bullets = "".join(
        f'<li style="margin:2px 0 2px 18px;"><b>Do:</b> {_rich(item)}</li>'
        for item in rec.get("do", [])
    )
    why = _rich(rec.get("why", ""))
    if catch_sentence:
        why = f"{why} {_esc(catch_sentence)}"
    check = str(rec.get("check", "")).strip().rstrip(".")
    check_html = (
        f'<div style="margin-top:6px;"><b>Check before trusting results:</b> '
        f"{_esc(check)}.</div>"
        if check
        else ""
    )
    return (
        f'<div class="rec-card" style="background:{bg};color:{fg};border:2px solid {border};'
        'border-radius:10px;padding:16px 20px;margin:4px 0 10px 0;">'
        '<h3 style="margin:0 0 8px 0;color:inherit;">✅ '
        f'{_esc(rec.get("title", ""))} '
        '<span style="font-size:0.7em;font-weight:400;opacity:0.8;">'
        f"({_esc(small)})</span></h3>"
        f'<div style="font-size:0.95rem;">{why}</div>'
        f'<ul style="margin:6px 0 0 0;padding:0;list-style:none;">{bullets}</ul>'
        f"{check_html}</div>"
    )


def review_note_html(review: ReviewResult | None) -> str:
    """Small, unobtrusive second-model line shown under the recommendation card.

    Shows only "Checked by a second model." when the review call actually ran
    (source "passed", "revised" or "kept", including a disagreement). No
    revised/kept bookkeeping and no reasoning: the detailed outcome stays in
    ``ReviewResult`` and the Review row of the routing log. Empty when there is
    no review (for example a deterministic fallback recommendation) or the
    review call failed (source "unavailable"), so the page never claims a check
    that did not happen.
    """
    if review is None or review.source not in ("passed", "revised", "kept"):
        return ""
    return (
        '<div class="review-note" style="font-size:0.82rem;opacity:0.75;'
        'margin:-4px 0 10px 4px;">'
        "🔎 Checked by a second model.</div>"
    )


# ------------------------------------------------------------------ red team
def _report_baseline(report: RedTeamReport) -> Mapping[str, Any] | None:
    """The no-failure row for the recommended design (None when not kept)."""
    baseline_for = getattr(report, "baseline_for", None)
    return baseline_for(report.recommended_design) if callable(baseline_for) else None


def redteam_headline(
    report: RedTeamReport,
    group_label: str = "",
    crash_table: Any = None,
    risk_ratings: Mapping[str, Mapping[str, object]] | None = None,
) -> str:
    """Counts plus the blind-spots sentence (#16/#21).

    "N attacks invented · M passed our validity check · K blind spots found:
    things to monitor during your test", plus "(J of them have a better
    design)" when at least one blind spot has a valid replacement design.
    """
    unique = report.unique_attacks() if hasattr(report, "unique_attacks") else report.attacks
    invented = len(unique)
    valid = [attack for attack in unique if attack.status == "valid"]
    passed = len(valid)
    baseline = _report_baseline(report)
    broke = 0
    fixed = 0
    for attack in valid:
        row = next(
            (r for r in attack.rows if r.get("design") == report.recommended_design),
            None,
        )
        if row is None or score_row(row, baseline)["verdict"] != BROKE:
            continue
        broke += 1
        fix = suggest_fix_for_attack(
            report,
            attack,
            group_label,
            crash_table=crash_table,
            risk_ratings=risk_ratings,
        )
        if fix is not None and fix != NO_FIX_MESSAGE:
            fixed += 1
    spots = "blind spot" if broke == 1 else "blind spots"
    headline = (
        f"{invented} attacks invented · {passed} passed our validity check · "
        f"{broke} {spots} found: things to monitor during your test"
    )
    if fixed:
        have = "has" if fixed == 1 else "have"
        headline += f" ({fixed} of them {have} a better design)"
    return headline


def _verdict_icon(verdict: str) -> str:
    if verdict == HELD:
        return "✅"
    if verdict in (COULDN_T_SCORE, TOO_NOISY):
        return "⚠️"
    return "❌"


def _verdict_phrase(verdict: Mapping[str, Any]) -> str:
    """Verdict first, then the plain-language reason (formal term in parentheses)."""
    if verdict["verdict"] == HELD:
        return "Held up"
    if verdict["verdict"] == BROKE:
        return f"Broke: {verdict['reason']}"
    if verdict["verdict"] == TOO_NOISY:
        return f"Too noisy to tell: {verdict['reason']}"
    return f"Couldn't score: {verdict['reason']}"


def redteam_table_html(
    report: RedTeamReport,
    group_label: str = "",
    crash_table: Any = None,
    risk_ratings: Mapping[str, Mapping[str, object]] | None = None,
) -> str:
    """Attack table: plain story, verdict + reason for the recommended design, fix or note.

    ``crash_table`` and ``risk_ratings`` let a fix suggestion avoid a design
    the crash test already flags as breaking at the smallest amount of a
    HIGH-rated risk (#30). A break with a valid replacement shows ❌ and the
    design fix; a break with no valid replacement shows ⚠️ with the watch-for
    note (#16/#21); ❌ appears only when a design fix exists.
    """
    head = (
        '<tr><th style="text-align:left;padding:6px 8px;">What could go wrong</th>'
        '<th style="text-align:left;padding:6px 8px;">What it did to the recommended design</th>'
        '<th style="text-align:left;padding:6px 8px;">Fix or note</th></tr>'
    )
    baseline = _report_baseline(report)
    unique = report.unique_attacks() if hasattr(report, "unique_attacks") else report.attacks
    rows: list[str] = []
    for attack in unique:
        if attack.status != "valid":
            status_text = (
                f"couldn't score: {MEMORY_ERROR_MESSAGE}"
                if is_memory_error(attack.error)
                else f"rejected: {_rejected_reason(attack.error)}"
            )
            rows.append(
                '<tr class="attack-rejected" style="color:#777777;background:#f3f3f3;">'
                f'<td style="padding:6px 8px;">“{_esc(attack.idea.title)}”</td>'
                f'<td style="padding:6px 8px;">{_esc(status_text)}</td>'
                '<td style="padding:6px 8px;">—</td></tr>'
            )
            continue
        row = next(
            (r for r in attack.rows if r.get("design") == report.recommended_design),
            None,
        )
        if row is None:
            rows.append(
                f'<tr><td style="padding:6px 8px;"><b>{_esc(attack.idea.title)}</b></td>'
                '<td style="padding:6px 8px;">not scored on the recommended design</td>'
                '<td style="padding:6px 8px;">—</td></tr>'
            )
            continue
        verdict = score_row(row, baseline)
        status = str(verdict["verdict"])
        if status == BROKE:
            fix = suggest_fix_for_attack(
                report,
                attack,
                group_label,
                crash_table=crash_table,
                risk_ratings=risk_ratings,
            )
            if fix is not None and fix != NO_FIX_MESSAGE:
                icon, note = "❌", fix
            else:
                # No design avoids this: amber watch-for note, not a red X.
                icon, note = "⚠️", no_fix_note(attack)
        elif status == COULDN_T_SCORE:
            icon = _verdict_icon(status)
            note = (
                "—"
                if is_memory_error(row.get("note"))
                else "check the attack's code"
            )
        else:
            icon, note = _verdict_icon(status), "—"
        rows.append(
            f'<tr><td style="padding:6px 8px;"><b>{_esc(attack.idea.title)}</b></td>'
            f'<td style="padding:6px 8px;">{_esc(_verdict_phrase(verdict))}</td>'
            f'<td style="padding:6px 8px;">{icon} {_esc(note)}</td></tr>'
        )
    return (
        '<table class="redteam-table" style="width:100%;border-collapse:collapse;'
        'color:inherit;font-size:0.9rem;">'
        '<thead style="border-bottom:1px solid rgba(128,128,128,0.4);">'
        f"{head}</thead><tbody>{''.join(rows)}</tbody></table>"
        '<div class="redteam-caveat" style="font-size:0.82rem;opacity:0.75;'
        f'margin:6px 0 0 2px;">{_esc(RED_TEAM_CAVEAT)}</div>'
    )


def _rejected_reason(error: str | None) -> str:
    """Short plain reason from a validation error (after the ':' prefix)."""
    if is_memory_error(error):
        return MEMORY_ERROR_MESSAGE
    text = (error or "").lower()
    if "moves_results" in text:
        return "didn't change the result"
    if "time limit" in text or "timeout" in text:
        return "took too long to run"
    if "not allowed" in text or "violation" in text:
        return "used something not allowed"
    if "no_op_at_zero" in text:
        return "changed the data even when switched off"
    if "keeps_columns" in text:
        return "dropped columns the simulation needs"
    if "code block" in text or "model call failed" in text:
        return "the model's reply had no complete module"
    if "runs" in text or "default intensity" in text:
        return "crashed when run"
    return "failed the automatic checks"


def redteam_timing_html(
    timings: Mapping[str, float],
    n_written: int,
    proposal_model: str | None = None,
) -> str:
    """'How the AI did this (Fireworks Nexus routing)' side box, as HTML.

    Per-step times and the plain total only — no "vs one model, one at a time"
    comparison (#8). The first row names the model Nexus actually served for
    the proposal call when the routing log recorded it (#14), else the neutral
    "proposal model".
    """
    def seconds(key: str) -> str:
        return f"{float(timings.get(key, 0.0)):.1f} s"

    served = str(proposal_model or "").strip()
    invent_label = (
        f"Invent attacks · {served}"
        if served and served.lower() != "auto"
        else "Invent attacks · proposal model"
    )
    rows = [
        (invent_label, seconds("invent")),
        (
            f"Write {n_written} simulations · fast models, in parallel",
            seconds("write"),
        ),
        ("Validity check + retry", seconds("check")),
        ("Run attacks against all designs", seconds("score")),
    ]
    body = "".join(
        '<tr><td style="padding:3px 0;border-bottom:1px solid rgba(128,128,128,0.2);">'
        f"{_esc(label)}</td>"
        '<td style="padding:3px 0;text-align:right;border-bottom:1px solid rgba(128,128,128,0.2);">'
        f"{_esc(value)}</td></tr>"
        for label, value in rows
    )
    total = seconds("total")
    return (
        '<div class="redteam-timing" style="border:1px solid #c9b8ee;background:#f5f0ff;'
        'color:#3b1d6e;border-radius:8px;padding:10px 12px;font-size:0.85rem;">'
        '<div style="font-weight:600;margin-bottom:4px;">How the AI did this '
        "(Fireworks Nexus routing)</div>"
        '<table style="width:100%;border-collapse:collapse;">'
        f"{body}"
        '<tr><td style="padding:5px 0;font-weight:700;">Total</td>'
        f'<td style="padding:5px 0;text-align:right;font-weight:700;">{total}</td></tr>'
        "</table></div>"
    )


def redteam_n_written(log: Any, report: RedTeamReport) -> int:
    """Number of attack simulations written, for the timing box label."""
    unique = report.unique_attacks() if hasattr(report, "unique_attacks") else report.attacks
    if unique:
        return len(unique)
    if log is not None:
        return len(
            [
                r for r in log.records
                if r.step.startswith(("Red team: write ", "Red team: retry "))
            ]
        )
    return 0


# ------------------------------------------------------------ pre-registration
def preregistration_markdown(
    context: Mapping[str, Any],
    rec: Mapping[str, Any],
    designs: Sequence[str],
    best_block_days: int | None = None,
) -> str:
    """Plain-text pre-registration: setup, chosen design, plan, checks."""
    group_label = str(context.get("group_label") or "")
    lines = [
        "# Pre-registration",
        "",
        "## Experiment",
        f"- Business: {context.get('business_type', '')}",
        f"- Change: {context.get('change', '')}",
        f"- Metric: {context.get('metric', '')} ({context.get('metric_unit', '')})",
        f"- Baseline: {format_setting(context.get('baseline'))} "
        f"per {context.get('baseline_period', '')}",
        f"- Smallest lift worth detecting: "
        f"{format_setting(context.get('minimum_effect_pct'))}%",
        f"- Duration: {format_setting(context.get('duration_days'))} days",
        f"- People in the test: {format_setting(context.get('n_users'))}",
        f"- Groups: {format_setting(context.get('n_groups'))} {group_label}".rstrip(),
        f"- What is shared: {_interference_subtitle(context.get('interference'))}",
        "",
        "## Design",
        f"- Chosen design: {rec.get('title', '')} "
        f"({design_small_print(rec.get('design', ''), best_block_days)})",
        f"- Why: {rec.get('why', '')}",
    ]
    if best_block_days and rec.get("design") == "switchback":
        lines.append(f"- Turn length: {int(best_block_days)} days")
    lines += ["", "## Analysis plan"]
    lines += [f"- Do: {item}" for item in rec.get("do", [])]
    if rec.get("check"):
        lines.append(f"- Check before trusting results: {rec['check']}")
    lines += [
        "",
        "## Designs compared",
        *[f"- {design_title(d, group_label)} ({design_small_print(d)})" for d in designs],
        "",
    ]
    return "\n".join(lines)
