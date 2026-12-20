"""Plain-language crash test: verdicts, wording, and guardrails.

Turns the simulation grid and the failure-intensity sweeps into one row per
design x problem with a ✅ / ⚠️ / ❌ verdict and a plain-English headline,
detail, and fix (see docs/plain-language.md). Nothing is simulated here — this
module only re-labels numbers the engine already produced, using the sweeps'
own pass rule (``sweeps.break_reasons`` / ``validation.pass_limits``) so the
break verdicts match the sweeps view exactly.
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd

from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.labels import design_title, groups_word
from experiment_flight_sim.sweeps import break_even, break_reasons
from experiment_flight_sim.validation import pass_limits

# Problems shown in the crash test. Peeking and SRM are guardrails, not cells:
# peeking breaks every design the same way and is covered by guardrails(),
# SRM likewise (and has no plug-in sweep).
PROBLEMS: tuple[str, ...] = ("none", "spillover", "carryover")

SUMMARY_COLUMNS: tuple[str, ...] = (
    "design",
    "problem",
    "verdict",
    "breaks_at",
    "icon",
    "headline",
    "detail",
    "fix",
)

ICONS: dict[str, str] = {
    "works": "✅",
    "never_breaks": "✅",
    "underpowered": "⚠️",
    "breaks_past": "⚠️",
    "needs_turns": "⚠️",
    "breaks_at_smallest": "❌",
    "cant_run": "❌",
    "not_applicable": "➖",
}

# The power floor for "too small to detect" (the 'everything goes to plan'
# verdict). Shared with the Recommend step so the design choice and the card
# text follow the same rule.
POWER_FLOOR = 0.5

CANT_RUN_HEADLINE = "Can't run with your setup"
# Designs that avoid spillover, in the order the fix lists them. Only those
# actually simulated for the scenario (and not blocked by the crash test) are
# named (#1/#18/#30).
SPILLOVER_FIX_DESIGNS: tuple[str, ...] = ("switchback", "geo")
SPILLOVER_FIX = "take turns by region (switchback) or split whole regions (geo)"
POWER_FIX = (
    "raise the smallest effect worth detecting, add more people, "
    "or use past behavior (CUPED)"
)
# Designs that randomize whole groups: more people inside a group does not
# sharpen them, and CUPED is a people-level design, so their "too small" fix
# is about groups and the size of the change.
GROUP_RANDOMIZED: frozenset[str] = frozenset({"switchback", "geo"})


def spillover_fix(
    designs: list[str] | tuple[str, ...],
    blocked: set[str] | frozenset[str] = frozenset(),
    group_label: str = "",
) -> str:
    """Fix text for a spillover break, naming only usable designs (#1/#18).

    Lists the spillover-proof designs that were actually simulated for this
    scenario and are not blocked by the crash test (a design that breaks at
    the smallest amount of a HIGH-rated risk, see :func:`high_risk_breaks`),
    with the scenario's own word for its groups. Empty when none qualifies.
    """
    options = [
        f"{design_title(design, group_label).lower()} ({design})"
        for design in SPILLOVER_FIX_DESIGNS
        if design in designs and design not in blocked
    ]
    return " or ".join(options)


def power_fix(design: str, group_label: str = "") -> str:
    """Fix text for a "too small to detect" cell (#18).

    Group-randomized designs (geo, switchback) need more groups or a bigger
    change; "add more people" and CUPED do not apply to them.
    """
    if design in GROUP_RANDOMIZED:
        groups = groups_word(group_label) or "groups"
        return f"add more {groups} or test a bigger change"
    return POWER_FIX


def _note(row: Mapping[str, object]) -> str:
    """The row's ``note`` as a clean string ('' when absent/blank/NaN)."""
    value = row.get("note", "") if hasattr(row, "get") else ""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def _cell(
    design: str,
    problem: str,
    verdict: str,
    breaks_at: float | None,
    headline: str,
    detail: str,
    fix: str,
) -> dict[str, object]:
    return {
        "design": design,
        "problem": problem,
        "verdict": verdict,
        "breaks_at": breaks_at,
        "icon": ICONS[verdict],
        "headline": headline,
        "detail": detail,
        "fix": fix,
    }


def _none_cell(
    design: str,
    grid_row: Mapping[str, object] | None,
    group_label: str = "",
) -> dict[str, object]:
    """"If everything goes to plan": driven by power, not by the break rule."""
    if grid_row is None:
        return _cell(
            design, "none", "cant_run", None, CANT_RUN_HEADLINE,
            "this design can't run with your setup", "",
        )
    note = _note(grid_row)
    if note:
        return _cell(design, "none", "cant_run", None, CANT_RUN_HEADLINE, note, "")
    power = float(grid_row.get("power", float("nan")))
    if not np.isfinite(power):
        return _cell(
            design, "none", "cant_run", None, CANT_RUN_HEADLINE,
            "this design can't run with your setup", "",
        )
    if power < POWER_FLOOR:
        return _cell(
            design, "none", "underpowered", None, "Too small to detect",
            "too small to detect reliably", power_fix(design, group_label),
        )
    return _cell(
        design, "none", "works", None, "Works",
        f"catches a real effect of your size {round(100 * power)} times out of 100",
        "",
    )


def _sweep_cell(
    design: str,
    problem: str,
    rows: list[dict[str, object]],
    n_runs: int,
    best_block_days: int | None,
) -> dict[str, object]:
    """One swept problem: where the design breaks, in plain words."""
    if not rows:
        # The plan left this failure mode out for this setup (e.g. spillover
        # when nothing is shared). That is not a failure to run: show a
        # neutral "likely low risk" cell instead of a red can't-run card.
        return _cell(
            design, problem, "not_applicable", None,
            "Likely low risk for you",
            "this problem doesn't seem to apply to your setup — but it can "
            "still happen, so keep it in mind",
            "",
        )
    for row in rows:
        note = _note(row)
        if note:
            return _cell(design, problem, "cant_run", None, CANT_RUN_HEADLINE, note, "")

    ordered = sorted(rows, key=lambda r: float(r["intensity"]))
    if any(
        all(
            not np.isfinite(float(row.get(key, float("nan"))))
            for key in ("bias_pct", "false_positive_rate", "ci_coverage")
        )
        for row in ordered
    ):
        # A row with no numbers at all: the design could not run this problem.
        return _cell(
            design, problem, "cant_run", None, CANT_RUN_HEADLINE,
            "this design can't run with your setup", "",
        )
    intensities = [float(r["intensity"]) for r in ordered]
    reason_lists = [break_reasons(row, n_runs) for row in ordered]
    broken = [bool(reasons) for reasons in reason_lists]
    # The sweeps' break-even rule, and nothing else: a design breaks at the
    # lowest intensity from which every higher intensity also fails. A single
    # failing point with passes around it is Monte Carlo noise at the pass-rule
    # boundary, not a break — even when it is the lowest tested amount.
    noisy_at: float | None = None
    if not any(broken):
        verdict, at = "never_breaks", None
    else:
        result = break_even(
            pd.DataFrame(
                {"intensity": intensities, "breaks": broken, "reasons": reason_lists}
            )
        )
        at = result["threshold"]
        noisy_at = result.get("noisy_at")
        if at is None:
            verdict = "never_breaks"  # isolated noisy point, not a break
        elif float(at) == intensities[0]:
            verdict = "breaks_at_smallest"
        else:
            verdict = "breaks_past"

    breaking = verdict in ("breaks_at_smallest", "breaks_past")
    noise_note = (
        "; one tested amount looked off, treated as noise (the amounts around it pass)"
        if noisy_at is not None and verdict == "never_breaks"
        else ""
    )
    if problem == "spillover":
        # Filled in by crash_test_summary once every row is known: the fix
        # names only designs that were simulated and are not blocked (#30).
        fix = ""
        if verdict == "never_breaks":
            headline = "Never breaks"
            detail = (
                "holds up at every amount of leaking we tested "
                f"(up to {intensities[-1]:.0%}){noise_note}"
            )
        elif verdict == "breaks_at_smallest":
            headline = "Breaks at the smallest amount"
            detail = f"even {intensities[0]:.0%} leaking makes it misleading"
        else:
            headline = f"Breaks past {at:.0%}"
            detail = f"{at:.0%} leaking or more makes it misleading"
    else:  # carryover
        if design == "switchback":
            fix = (
                f"switch every {best_block_days} days "
                "and skip the first day of each turn"
                if best_block_days
                else "switch less often (longer turns) and skip the first day of each turn"
            ) if breaking else ""
        else:
            fix = (
                "switch less often (longer turns) and skip the first day of each turn"
                if breaking
                else ""
            )
        if verdict == "never_breaks":
            headline = "Never breaks"
            detail = (
                "holds up at every amount of lingering we tested "
                f"(up to {intensities[-1]:.0%}){noise_note}"
            )
        elif verdict == "breaks_at_smallest":
            if design == "switchback" and best_block_days:
                headline = "Breaks with short turns"
                detail = (
                    f"shorter turns than {best_block_days} days "
                    "give a misleading answer"
                )
            else:
                headline = "Breaks at the smallest amount"
                detail = (
                    f"even {intensities[0]:.0%} of the effect lingering "
                    "gives a misleading answer"
                )
        else:
            headline = f"Breaks past {at:.0%}"
            detail = f"{at:.0%} of the effect lingering or more gives a misleading answer"
    return _cell(design, problem, verdict, at, headline, detail, fix)


def _bias_within_limit(row: Mapping[str, object], n_runs: int) -> bool:
    """|bias_pct| under the bias limit, widened by the row's own MC noise."""
    bias = float(row.get("bias_pct", float("nan")))
    if not np.isfinite(bias):
        return False
    limit = pass_limits(
        n_runs,
        sd_estimate=row.get("sd_estimate"),
        true_effect=row.get("true_effect"),
    )["bias_max_pct"]
    return abs(bias) < limit


def _recommended_block(block_sweep: pd.DataFrame, n_runs: int) -> int | None:
    """Block length with the lowest bias (smallest |bias_pct|), ties to shorter.

    Mirrors ``sweeps.sweep_block_days``'s recommendation rule (#28): the
    table only holds lengths that give every group at least 2 turns of each
    version, and the pick is the least-biased one, never the shortest one
    inside a wide Monte Carlo noise band. ``n_runs`` is kept in the signature
    for callers; the rule no longer depends on it.
    """
    del n_runs
    if block_sweep is None or block_sweep.empty:
        return None
    finite = [
        r for r in block_sweep.to_dict("records")
        if np.isfinite(float(r.get("bias_pct", float("nan"))))
    ]
    if not finite:
        return None
    least = min(finite, key=lambda r: (abs(float(r["bias_pct"])), int(r["block_days"])))
    return int(least["block_days"])


def _block_sweep_cell(
    design: str, block_sweep: pd.DataFrame, n_runs: int
) -> dict[str, object]:
    """Switchback x carryover judged at the recommended turn length."""
    best = _recommended_block(block_sweep, n_runs)
    if best is None:
        return _cell(
            design, "carryover", "cant_run", None, CANT_RUN_HEADLINE,
            "this design can't run with your setup", "",
        )
    picked = block_sweep[block_sweep["block_days"].astype(int) == best]
    row = picked.iloc[0].to_dict() if len(picked) else {}
    note = _note(row)
    if note:
        return _cell(design, "carryover", "cant_run", None, CANT_RUN_HEADLINE, note, "")
    bias = float(row.get("bias_pct", float("nan")))
    if not np.isfinite(bias):
        return _cell(
            design, "carryover", "cant_run", None, CANT_RUN_HEADLINE,
            "this design can't run with your setup", "",
        )
    if _bias_within_limit(row, n_runs):
        return _cell(
            design, "carryover", "works", None,
            f"Works with {best}-day turns",
            f"switch every {best} days; shorter turns give a misleading answer",
            "",
        )
    return _cell(
        design, "carryover", "needs_turns", None,
        f"Needs {best}-day turns",
        f"even with {best}-day turns it shows about {100 + bias:.0f}% of the real effect",
        f"switch every {best} days and skip the first day of each turn (not simulated yet)",
    )


def _carryover_not_applicable_cell(design: str) -> dict[str, object]:
    """Carryover for a design where every unit/cluster stays in one arm.

    Only a switchback varies treatment over time, so a lingering effect cannot
    cross between arms anywhere else (see ``failures/carryover.py``).
    """
    return _cell(
        design, "carryover", "not_applicable", None,
        "Doesn't apply",
        "everyone stays in the same group for the whole test, so a lingering "
        "effect cannot cross between groups",
        "",
    )


def crash_test_summary(
    grid: pd.DataFrame,
    sweeps: pd.DataFrame,
    n_runs: int,
    *,
    best_block_days: int | None = None,
    block_sweep: pd.DataFrame | None = None,
    group_label: str = "",
    risk_ratings: Mapping[str, Mapping[str, object]] | None = None,
) -> pd.DataFrame:
    """One plain-language row per design x problem (none / spillover / carryover).

    Parameters
    ----------
    grid:
        ``run_simulation`` output (the ``none`` rows drive the "everything goes
        to plan" verdict via power).
    sweeps:
        ``sweep_cells`` / ``sweep_failure`` output; the spillover and carryover
        verdicts come from its rows and the sweeps' own pass rule at ``n_runs``.
    n_runs:
        Monte Carlo runs behind the numbers; sets the noise-aware pass limits.
    best_block_days:
        Recommended switchback turn length (from ``sweep_block_days``); used in
        the carryover-on-switchback wording. Optional — without it the fix says
        "longer turns" instead of a specific number.
    block_sweep:
        The table returned by ``sweeps.sweep_block_days``. When given, the
        switchback x carryover row is judged at the recommended turn length
        (shortest block within the bias limit, else the least-biased one)
        instead of the 1-day carryover sweep. When None, the sweep-based
        wording above is kept.
    group_label:
        The user's word for their groups ("city", "company"…). Fixes use its
        plural/singular instead of a hardcoded "region" (#1/#18).
    risk_ratings:
        The intake's per-risk rating mapping. A spillover fix never names a
        design that breaks at the smallest amount of a HIGH-rated risk (#30).
    """
    designs = list(grid["design"].drop_duplicates()) if not grid.empty else (
        list(sweeps["design"].drop_duplicates()) if not sweeps.empty else []
    )
    rows: list[dict[str, object]] = []
    for design in designs:
        none_rows = grid[
            (grid["design"] == design) & (grid["failure"] == "none")
        ] if not grid.empty else pd.DataFrame()
        grid_row = none_rows.iloc[0].to_dict() if len(none_rows) else None
        rows.append(_none_cell(design, grid_row, group_label))
        for problem in ("spillover", "carryover"):
            if problem == "carryover" and design != "switchback":
                # Only a switchback varies treatment over time; other designs
                # (user_level, geo, a future cuped) never switch arms.
                rows.append(_carryover_not_applicable_cell(design))
                continue
            if problem == "carryover" and design == "switchback" and block_sweep is not None:
                rows.append(_block_sweep_cell(design, block_sweep, n_runs))
                continue
            part = sweeps[
                (sweeps["design"] == design) & (sweeps["failure"] == problem)
            ] if not sweeps.empty else pd.DataFrame()
            rows.append(
                _sweep_cell(design, problem, part.to_dict("records"), n_runs, best_block_days)
            )
    table = pd.DataFrame(rows, columns=list(SUMMARY_COLUMNS))
    if not table.empty:
        # A spillover fix names only the spillover-proof designs that were
        # simulated here, are not the breaking design itself, and do not break
        # at the smallest amount of a HIGH-rated risk (#1/#18/#30).
        blocked = set(high_risk_breaks(table, risk_ratings))
        for index, row in table.iterrows():
            if row["problem"] != "spillover":
                continue
            if row["verdict"] not in ("breaks_at_smallest", "breaks_past"):
                continue
            candidates = [d for d in designs if d != row["design"]]
            table.at[index, "fix"] = spillover_fix(candidates, blocked, group_label)
    return table


def _peeking_fpr(sweeps: pd.DataFrame, looks: int, design: str) -> float | None:
    """The design's false-positive rate at the user's check frequency.

    Uses the nearest tested frequency if the exact one was not swept. Falls
    back to user_level when the requested design has no peeking rows.
    """
    if sweeps is None or sweeps.empty or "failure" not in sweeps:
        return None
    peek = sweeps[sweeps["failure"] == "peeking"]
    if "design" in peek.columns:
        chosen = peek[peek["design"] == design]
        if chosen.empty and design != "user_level":
            chosen = peek[peek["design"] == "user_level"]
        if not chosen.empty:
            peek = chosen
    if peek.empty:
        return None
    intensities = peek["intensity"].astype(float)
    nearest = intensities.iloc[(intensities - looks).abs().argsort()].iloc[0]
    at_freq = peek[intensities == nearest]
    rates = pd.to_numeric(at_freq["false_positive_rate"], errors="coerce").dropna()
    return float(rates.max()) if len(rates) else None


def _srm_message(loss_pct: int, rating: Mapping[str, object] | None) -> str:
    """SRM guardrail message following the intake's risk rating.

    A missing rating (or medium/high) keeps the concrete 160% example; none/low
    give a short calm note that still asks for the 50/50 split check.
    """
    level = str((rating or {}).get("level") or "").strip().lower()
    why = str((rating or {}).get("why") or "").strip().rstrip(".")
    if level == "none":
        reason = f" — {why}" if why else ""
        return (
            f"Sample ratio mismatch isn't expected to be a problem here{reason}. "
            "It is still worth checking that the split is close to 50/50 "
            "(a chi-square test) before trusting results."
        )
    if level == "low":
        reason = f": {why}" if why else ""
        return (
            f"Sample ratio mismatch is unlikely here{reason}. Still check that the "
            "split is close to 50/50 (a chi-square test) before trusting results."
        )
    flagged = f" For your setup: {why}." if why else ""
    return (
        "Sample ratio mismatch isn't in the grid because it breaks every design "
        f"the same way.{flagged} If even {loss_pct}% of your least-active treated "
        "users silently drop out (for example, the new version crashes on old "
        "phones), the treated group looks better than it is: the estimate is biased "
        "upward by about 160% and every design here would call it a win. Check that "
        "the split is close to 50/50 (a chi-square test) before trusting any result."
    )


def guardrails(
    spec: Mapping[str, object],
    sweeps: pd.DataFrame,
    n_runs: int,
    design: str | None = None,
    risk_ratings: Mapping[str, Mapping[str, object]] | None = None,
) -> list[dict[str, object]]:
    """Plain-language guardrail notes: peeking and sample ratio mismatch.

    Each item is ``{problem, title, message, fixes}``. These problems are not
    crash-test cells: they break every design the same way, so the fix is about
    process, not design choice. ``design`` is the recommended design — the
    peeking message quotes that design's false-win rate at the user's check
    frequency (user_level when not given). ``risk_ratings`` is the intake's
    per-risk rating mapping (``{risk: {"level", "why"}}``); the SRM message
    follows the ``srm`` rating, and None keeps the medium/high wording.
    """
    full_spec = {**SIMULATION_DEFAULTS, **(dict(spec) if spec else {})}
    looks = int(full_spec["peek_daily"])
    days = int(full_spec["days"])

    fpr = _peeking_fpr(sweeps, looks, design or "user_level")
    if fpr is not None and fpr > 0 and np.isfinite(fpr):
        odds = round(1.0 / fpr)
        message = (
            f"Checking results {looks} times over {days} days and stopping at the "
            "first good-looking result raises the chance of a false win from "
            f"1 in 20 to about 1 in {odds}."
        )
    else:
        message = (
            f"Checking results {looks} times over {days} days and stopping at the "
            "first good-looking result raises the chance of a false win well above "
            "the intended 1 in 20."
        )
    peeking = {
        "problem": "peeking",
        "title": "Stopping early when it looks good",
        "message": message,
        "fixes": [
            "pick the end date now and don't stop at the first good-looking result",
            "if you want to stop early, use a sequential test, e.g. O'Brien-Fleming",
        ],
    }

    loss_pct = round(100 * float(full_spec["srm_loss"]))
    ratings = risk_ratings or {}
    srm = {
        "problem": "srm",
        "title": "Some people never get the change",
        "message": _srm_message(loss_pct, ratings.get("srm")),
        "fixes": [
            "check that the split is close to 50/50 (a chi-square test) "
            "before trusting results"
        ],
    }
    return [peeking, srm]


def peeking_odds_by_design(
    sweeps: pd.DataFrame, looks: int
) -> dict[str, int | None]:
    """Per-design "fake win 1 in N" odds at the user's check frequency.

    The same number :func:`guardrails` puts on the peeking card, per design
    (falling back to user_level for designs with no peeking rows), so the
    recommendation card can quote it and be checked against it (#3/#13).
    """
    if sweeps is None or sweeps.empty or "failure" not in sweeps:
        return {}
    peek = sweeps[sweeps["failure"] == "peeking"]
    if peek.empty:
        return {}
    designs = (
        [str(d) for d in peek["design"].drop_duplicates()]
        if "design" in peek.columns
        else ["user_level"]
    )
    odds: dict[str, int | None] = {}
    for design in designs:
        fpr = _peeking_fpr(sweeps, looks, design)
        odds[design] = (
            int(round(1.0 / fpr)) if fpr and fpr > 0 and np.isfinite(fpr) else None
        )
    return odds


def all_underpowered(crash: pd.DataFrame) -> bool:
    """True when no design catches the effect even if everything goes to plan.

    Follows the crash test's own verdicts: at least one design ran and every
    design that ran is "too small to detect" (no design is "works"). Designs
    that cannot run do not disqualify the verdict — they are not an
    alternative, they are absent.
    """
    if crash is None or crash.empty or "verdict" not in crash.columns:
        return False
    none_rows = crash[crash["problem"] == "none"]
    if none_rows.empty:
        return False
    if (none_rows["verdict"] == "works").any():
        return False
    return bool((none_rows["verdict"] == "underpowered").any())


def high_risk_breaks(
    crash: pd.DataFrame,
    risk_ratings: Mapping[str, Mapping[str, object]] | None,
) -> dict[str, list[str]]:
    """Designs that break at the smallest amount of a risk rated HIGH.

    ``{design: [problem, ...]}`` for crash-test cells with the
    "Breaks at the smallest amount" verdict in a column the intake rated
    "high" for this setup. Such a design must never be recommended while
    another design is absent from this mapping — its survival at the
    illustrative default intensities is not evidence (issue #22).
    """
    breaks: dict[str, list[str]] = {}
    if crash is None or crash.empty or "verdict" not in crash.columns:
        return breaks
    if not risk_ratings:
        return breaks
    smallest = crash[crash["verdict"] == "breaks_at_smallest"]
    for _, row in smallest.iterrows():
        problem = str(row["problem"])
        rating = risk_ratings.get(problem) or {}
        level = str(rating.get("level") or "").strip().lower() if hasattr(rating, "get") else ""
        if level == "high":
            breaks.setdefault(str(row["design"]), []).append(problem)
    return breaks
