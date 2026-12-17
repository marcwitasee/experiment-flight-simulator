"""Design x failure matrix for the results page: plain text + exposure colour.

Each cell is written by code from the simulation row and the failure's sweep:
- red: the design fails the pass rule at the default failure intensity
- amber: it passes at the default intensity but breaks somewhere in the swept range
- green: it holds across the whole swept range (or has no sweep and passes)
- grey: the cell could not be simulated (missing or NaN result)

Pass rule (same as validation and the sweeps): |bias| >= 5% of the true effect,
false-positive rate > 7%, or coverage < 93%.
"""

from __future__ import annotations

import html
import math
from collections.abc import Mapping, Sequence
from typing import Any

import pandas as pd

from experiment_flight_sim.sweeps import FAILURE_SWEEPS, break_even
from experiment_flight_sim.validation import COVERAGE_RANGE, FPR_RANGE, MAX_ABS_BIAS_PCT

DESIGN_PLAIN: dict[str, str] = {
    "user_level": "Split customers 50/50",
    "switchback": "Alternate groups over time",
    "geo": "Assign whole groups",
    "cuped": "Adjust for past behavior",
}
FAILURE_PLAIN: dict[str, str] = {
    "none": "No problems",
    "spillover": "Customers affect each other",
    "peeking": "Checking results early",
    "carryover": "Effect lingers",
    "srm": "Some users never get the change",
}
LOW_POWER = 0.80

# Light pastel fills with dark text read on both Streamlit themes; labels
# inherit the page's text colour instead of hard-coding a theme colour.
_COLORS: dict[str, tuple[str, str]] = {
    "red": ("#fde2e1", "#8a1c1c"),
    "amber": ("#fff0d1", "#7a4a00"),
    "green": ("#dcf5e3", "#145a2a"),
    "grey": ("#e9e9e9", "#555555"),
}


def _plural(label: str) -> str:
    if label.endswith("y"):
        return label[:-1] + "ies"
    if label.endswith("s"):
        return label
    return label + "s"


def design_label(design: str, group_label: str = "") -> str:
    """Plain-language row label for a design."""
    if design == "switchback":
        groups = group_label.strip().lower()
        if groups and groups not in ("group", "groups"):
            return f"Alternate {_plural(groups)} over time"
        return "Alternate groups over time"
    return DESIGN_PLAIN.get(design, design)


def failure_label(failure: str) -> str:
    """Plain-language column label for a failure mode."""
    return FAILURE_PLAIN.get(failure, failure)


def _round_pct(fraction: float) -> int:
    """Round a fraction (0-1) to a whole percent, half up (0.145 -> 15%)."""
    return int(math.floor(fraction * 100 + 0.5 + 1e-9))


def _bias_phrase(bias_pct: float) -> str:
    magnitude = int(math.floor(abs(bias_pct) + 0.5 + 1e-9))
    if bias_pct < 0:
        return f"Underestimates by ~{magnitude}%"
    return f"Overestimates by ~{magnitude}%"


def _level_phrase(failure: str, value: float) -> str:
    if failure == "peeking":
        return f"{int(value)} looks"
    if failure == "spillover":
        return f"{float(value) * 100:g}% of the lift leaks"
    if failure == "carryover":
        return f"{float(value) * 100:g}% of the effect lingers"
    return f"{value:g}"


def _break_clause(failure: str, value: float) -> str:
    """'breaks once 10% of the lift leaks' / 'breaks after 2 looks'."""
    if failure == "peeking":
        return f"breaks after {int(value)} looks"
    return f"breaks once {_level_phrase(failure, value)}"


def _number_phrase(bias: float, fpr: float, coverage: float) -> str:
    """The default-intensity number in plain words ('~27% low', 'fake wins 15% ...')."""
    if abs(bias) >= MAX_ABS_BIAS_PCT:
        magnitude = int(math.floor(abs(bias) + 0.5 + 1e-9))
        return f"~{magnitude}% {'low' if bias < 0 else 'high'}"
    if fpr > FPR_RANGE[1]:
        return f"fake wins {_round_pct(fpr)}% of the time"
    return f"right answer missed {_round_pct(1 - coverage)}% of the time"


def _sweep_info(failure: str, sweep: pd.DataFrame | None) -> dict[str, Any]:
    if sweep is None or sweep.empty or "breaks" not in sweep.columns:
        return {
            "has_sweep": False,
            "any_break": False,
            "lowest_breaks": False,
            "first_break": None,
            "threshold": None,
        }
    ordered = sweep.sort_values("intensity")
    breaks = [bool(b) for b in ordered["breaks"].tolist()]
    intensities = [float(v) for v in ordered["intensity"].tolist()]
    any_break = any(breaks)
    first_break = intensities[breaks.index(True)] if any_break else None
    result = break_even(ordered)
    return {
        "has_sweep": True,
        "any_break": any_break,
        "lowest_breaks": bool(breaks[0]) if breaks else False,
        "first_break": first_break,
        "threshold": result["threshold"],
    }


def _is_missing(value: Any) -> bool:
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return True


def cell_status_and_text(
    row: Mapping[str, Any] | None,
    sweep: pd.DataFrame | None,
    failure: str,
) -> tuple[str, str]:
    """Return ``(status, text)`` for one design x failure cell.

    ``status`` is one of ``"red"``, ``"amber"``, ``"green"``, ``"grey"``.
    """
    if row is None:
        return "grey", "Couldn't simulate"
    try:
        bias = float(row["bias_pct"])
        fpr = float(row["false_positive_rate"])
        coverage = float(row["ci_coverage"])
        power = float(row.get("power", float("nan")))
    except (KeyError, TypeError, ValueError):
        return "grey", "Couldn't simulate"
    if _is_missing(bias) or _is_missing(fpr) or _is_missing(coverage):
        return "grey", "Couldn't simulate"

    bias_bad = abs(bias) >= MAX_ABS_BIAS_PCT
    fpr_bad = fpr > FPR_RANGE[1]
    coverage_bad = coverage < COVERAGE_RANGE[0]

    if failure not in FAILURE_SWEEPS:
        # Columns without an intensity sweep (none, srm) keep the direct text.
        if failure == "none":
            if bias_bad:
                return "red", _bias_phrase(bias)
            if fpr_bad:
                return "red", f"Fake wins {_round_pct(fpr)}% of the time"
            if coverage_bad:
                return "red", f"Right answer missed {_round_pct(1 - coverage)}% of the time"
            text = "Holds up"
            if not _is_missing(power) and power < LOW_POWER:
                text += f" — low power ({_round_pct(power)}%)"
            return "green", text
        if bias_bad:
            return "red", _bias_phrase(bias)
        if fpr_bad:
            return "red", f"Fake wins {_round_pct(fpr)}% of the time"
        if coverage_bad:
            return "red", f"Right answer missed {_round_pct(1 - coverage)}% of the time"
        return "green", "Holds up"

    # Swept failure modes: headline + a second line with the number.
    info = _sweep_info(failure, sweep)
    number = _number_phrase(bias, fpr, coverage)
    if bias_bad or fpr_bad or coverage_bad:
        headline = (
            "Breaks even when the problem is mild"
            if info["lowest_breaks"]
            else "Breaks at typical levels"
        )
        if info["threshold"] is not None:
            second = f"{number} · {_break_clause(failure, info['threshold'])}"
        elif info["any_break"]:
            second = (
                f"{number} · {_break_clause(failure, info['first_break'])} "
                "(not consistently)"
            )
        else:
            second = number
        return "red", f"{headline}\n{second}"

    if info["any_break"]:
        if info["threshold"] is not None:
            return (
                "amber",
                "Only breaks when the problem is severe\n"
                + _break_clause(failure, info["threshold"]),
            )
        # No consistent break: one noisy point, not "severe".
        noisy = _level_phrase(failure, info["first_break"])
        return "amber", f"Holds up at typical strength\none noisy failure at {noisy}"
    if info["has_sweep"]:
        return "green", "Holds up at every level tested"
    return "green", "Holds up"


def build_matrix(
    results: pd.DataFrame | None,
    sweeps: pd.DataFrame | None,
    designs: Sequence[str],
    failures: Sequence[str],
    group_label: str = "",
) -> dict[str, Any]:
    """Build the matrix data: columns plus one row per design with cells."""
    rows: list[dict[str, Any]] = []
    for design in designs:
        cells: list[dict[str, str]] = []
        for failure in failures:
            row = None
            if results is not None and not results.empty:
                match = results[
                    (results["design"] == design) & (results["failure"] == failure)
                ]
                if len(match):
                    row = match.iloc[0].to_dict()
            sweep = None
            if sweeps is not None and not sweeps.empty:
                sub = sweeps[(sweeps["design"] == design) & (sweeps["failure"] == failure)]
                if len(sub):
                    sweep = sub
            status, text = cell_status_and_text(row, sweep, failure)
            cells.append(
                {
                    "failure": failure,
                    "failure_label": failure_label(failure),
                    "status": status,
                    "text": text,
                }
            )
        rows.append(
            {
                "design": design,
                "design_label": design_label(design, group_label),
                "cells": cells,
            }
        )
    return {"columns": [failure_label(f) for f in failures], "rows": rows}


def render_matrix_html(matrix: Mapping[str, Any]) -> str:
    """Render the matrix as a dark-theme HTML table (cells carry CSS classes)."""
    header_cells = "".join(
        '<th style="text-align:left;padding:8px;color:inherit;font-weight:600;'
        'border-bottom:1px solid rgba(128,128,128,0.4);">'
        + html.escape(str(column), quote=False)
        + "</th>"
        for column in matrix["columns"]
    )
    body: list[str] = []
    for row in matrix["rows"]:
        cells: list[str] = []
        for cell in row["cells"]:
            background, foreground = _COLORS.get(cell["status"], _COLORS["grey"])
            text_html = html.escape(cell["text"], quote=False).replace("\n", "<br>")
            cells.append(
                f'<td class="matrix-cell {cell["status"]}" '
                f'style="background:{background};color:{foreground};'
                "border:1px solid rgba(128,128,128,0.35);border-radius:6px;padding:8px;"
                'vertical-align:top;font-size:0.85rem;">'
                + text_html
                + "</td>"
            )
        body.append(
            '<tr><th style="text-align:left;padding:8px;color:inherit;'
            'font-weight:600;">' + html.escape(row["design_label"], quote=False) + "</th>"
            + "".join(cells)
            + "</tr>"
        )
    return (
        '<table class="design-failure-matrix" style="width:100%;'
        'border-collapse:separate;border-spacing:4px;color:inherit;">'
        f"<thead><tr><th></th>{header_cells}</tr></thead>"
        "<tbody>" + "".join(body) + "</tbody></table>"
    )


SRM_BAR_TEXT = (
    "Affects every design: some customers may never actually get the change (e.g. old "
    "app versions). The test would show a fake win — about {pct}% too high here. Fix: "
    "only include customers who can get the change, and check both groups are the same "
    "size before reading results."
)
SRM_BAR_TEXT_NO_NUMBER = (
    "Affects every design: some customers may never actually get the change (e.g. old "
    "app versions). The test would show a fake win. Fix: only include customers who can "
    "get the change, and check both groups are the same size before reading results."
)


def srm_bar_text(results: pd.DataFrame | None, designs: Sequence[str] | None = None) -> str | None:
    """Plain-words SRM bar text, using the average overestimate across designs."""
    if results is None or results.empty or "failure" not in results.columns:
        return None
    rows = results[results["failure"] == "srm"]
    if designs is not None and "design" in rows.columns:
        rows = rows[rows["design"].isin(list(designs))]
    if rows.empty:
        return None
    values = [float(v) for v in rows["bias_pct"].tolist() if not _is_missing(v)]
    if not values:
        return SRM_BAR_TEXT_NO_NUMBER
    average = sum(abs(v) for v in values) / len(values)
    pct = int(math.floor(average + 0.5 + 1e-9))
    return SRM_BAR_TEXT.format(pct=pct)


def render_srm_bar(text: str) -> str:
    """Red full-width bar shown directly under the matrix when srm is planned."""
    return (
        '<div class="srm-bar srm-bar-red" style="background:#fde2e1;color:#8a1c1c;'
        "border:1px solid #e3a5a0;border-radius:6px;padding:10px 12px;margin-top:8px;"
        'font-size:0.9rem;width:100%;box-sizing:border-box;">'
        + html.escape(text, quote=False)
        + "</div>"
    )
