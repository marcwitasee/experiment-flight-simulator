"""Altair charts for the results page's "Show the math" section.

Pure module: no Streamlit imports. Each builder takes a DataFrame the app
already produces and returns an Altair chart; the app renders it with
``st.altair_chart(chart, width="stretch")`` so no pixel width is set here.

Design rules followed throughout:

- One y-axis per chart (never dual axis); recessive grid and axes.
- Designs keep a fixed colour regardless of which designs are present
  (user_level blue, switchback orange, geo aqua, cuped yellow, else violet).
- Thin marks: 2px lines, points of at least 8px area-equivalent.
- Rates (0-1) are shown as percentages; ``bias_pct`` is already a percentage.
- Rows with non-finite values (stub/NaN rows) are dropped before plotting.
"""

from collections.abc import Mapping
from typing import Any

import altair as alt
import pandas as pd

RAW_METRICS: dict[str, str] = {
    "bias_pct": "Bias %",
    "false_positive_rate": "False-positive rate",
    "power": "Power",
    "ci_coverage": "Coverage",
}

# Metrics stored as 0-1 rates; shown as percent on the charts.
_RATE_METRICS = frozenset({"false_positive_rate", "power", "ci_coverage"})

_AXIS_TITLES: dict[str, str] = {
    "bias_pct": "Bias %",
    "false_positive_rate": "False-positive rate (%)",
    "power": "Power (%)",
    "ci_coverage": "Coverage (%)",
}

# Validated categorical palette (light mode), fixed order.
BLUE = "#257de0"
ORANGE = "#f47230"
AQUA = "#00b894"
YELLOW = "#f2a600"
VIOLET = "#6a4ce2"

DESIGN_ORDER: tuple[str, ...] = ("user_level", "switchback", "geo", "cuped")
DESIGN_COLORS: dict[str, str] = {
    "user_level": BLUE,
    "switchback": ORANGE,
    "geo": AQUA,
    "cuped": YELLOW,
}
UNKNOWN_DESIGN_COLOR = VIOLET

FAILURE_ORDER: tuple[str, ...] = ("none", "spillover", "peeking", "carryover")

# Neutral chrome colours (never series colours).
_ZERO_RULE_COLOR = "#8a8f98"
_GRID_COLOR = "#e3e5e8"
_TEXT_COLOR = "#5b616b"

BIAS_MEASURE = "Bias %"
FPR_MEASURE = "False-positive rate %"
_MEASURE_DASH = {BIAS_MEASURE: [1, 0], FPR_MEASURE: [6, 4]}
_MEASURE_COLOR = {BIAS_MEASURE: BLUE, FPR_MEASURE: ORANGE}

_LINE_WIDTH = 2
_POINT_SIZE = 64  # Vega-Lite size is area in px^2: 64 ~ an 8px point.


def _label(mapping: Mapping[str, str] | None, key: Any) -> str:
    """Return the display label for ``key``, falling back to the key itself."""
    key_str = str(key)
    if mapping is None:
        return key_str
    return str(mapping.get(key_str, key_str))


def _finite(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Keep only rows whose ``columns`` are present, numeric and finite."""
    out = frame.copy()
    for col in columns:
        if col not in out.columns:
            out[col] = float("nan")
        out[col] = pd.to_numeric(out[col], errors="coerce")
    mask = pd.Series(True, index=out.index)
    for col in columns:
        mask &= out[col].notna() & out[col].abs().ne(float("inf"))
    return out.loc[mask]


def _design_scale(
    designs: list[str], design_labels: Mapping[str, str] | None
) -> tuple[list[str], list[str]]:
    """Return (domain of design labels, matching colours) for the designs shown.

    Only designs present in the data get a legend entry. Colours are looked up
    by design key, so a design keeps its colour whichever other designs are on
    the chart. Unknown designs are appended in violet.
    """
    present = {str(d) for d in designs}
    keys = [key for key in DESIGN_ORDER if key in present]
    keys += sorted(present - set(DESIGN_ORDER))
    domain: list[str] = []
    colors: list[str] = []
    for key in keys:
        label = _label(design_labels, key)
        if label in domain:
            continue
        domain.append(label)
        colors.append(DESIGN_COLORS.get(key, UNKNOWN_DESIGN_COLOR))
    return domain, colors


def _axis(title: str, **kwargs: Any) -> alt.Axis:
    """A recessive axis: light grid, no domain line, neutral text."""
    return alt.Axis(
        title=title,
        gridColor=_GRID_COLOR,
        domain=False,
        tickColor=_GRID_COLOR,
        labelColor=_TEXT_COLOR,
        titleColor=_TEXT_COLOR,
        **kwargs,
    )


def _zero_rule(y_title: str) -> alt.Chart:
    """A neutral horizontal rule at y = 0 (shares the chart's single y-axis)."""
    return (
        alt.Chart(pd.DataFrame({"value": [0.0]}))
        .mark_rule(color=_ZERO_RULE_COLOR, strokeWidth=1)
        .encode(y=alt.Y("value:Q", axis=_axis(y_title)))
    )


def raw_results_chart(
    results: pd.DataFrame,
    metric: str = "bias_pct",
    design_labels: Mapping[str, str] | None = None,
    failure_labels: Mapping[str, str] | None = None,
) -> alt.LayerChart:
    """Grouped bars: one metric per failure mode, coloured by design."""
    if metric not in RAW_METRICS:
        raise ValueError(f"Unknown metric {metric!r}; choose from {sorted(RAW_METRICS)}")

    frame = _finite(results, [metric])
    for col in ("design", "failure"):
        if col not in frame.columns:
            frame[col] = ""
    scale_factor = 100.0 if metric in _RATE_METRICS else 1.0
    data = pd.DataFrame(
        {
            "design": frame["design"].map(lambda d: _label(design_labels, d)),
            "failure": frame["failure"].map(lambda f: _label(failure_labels, f)),
            "value": frame[metric].astype(float) * scale_factor,
        }
    )

    failure_keys = [str(f) for f in frame["failure"].unique()]
    ordered = [f for f in FAILURE_ORDER if f in failure_keys]
    ordered += sorted(f for f in failure_keys if f not in FAILURE_ORDER)
    failure_sort = [_label(failure_labels, f) for f in ordered]

    domain, colors = _design_scale(list(frame["design"].unique()), design_labels)
    title = _AXIS_TITLES[metric]

    bars = (
        alt.Chart(data)
        .mark_bar(cornerRadiusEnd=4, size=14)
        .encode(
            x=alt.X(
                "failure:N",
                sort=failure_sort,
                axis=_axis("Failure mode", labelAngle=0, grid=False),
            ),
            xOffset=alt.XOffset("design:N", sort=domain),
            y=alt.Y("value:Q", axis=_axis(title)),
            color=alt.Color(
                "design:N",
                scale=alt.Scale(domain=domain, range=colors),
                legend=alt.Legend(title="Design"),
            ),
            tooltip=[
                alt.Tooltip("design:N", title="Design"),
                alt.Tooltip("failure:N", title="Failure mode"),
                alt.Tooltip("value:Q", title=title, format=".1f"),
            ],
        )
    )
    return alt.layer(bars, _zero_rule(title))


def _sweep_x(failure: str) -> tuple[str, float]:
    """Axis title and multiplier for a sweep's intensity column."""
    if failure == "peeking":
        return "Number of looks", 1.0
    return "Share (%)", 100.0


def sweep_chart(
    sweeps: pd.DataFrame,
    failure: str,
    show_fpr: bool = False,
    design_labels: Mapping[str, str] | None = None,
) -> alt.LayerChart:
    """Lines of bias (and optionally false-positive rate) vs intensity."""
    frame = sweeps
    if "failure" in frame.columns:
        frame = frame.loc[frame["failure"].astype(str) == failure]
    if "design" not in frame.columns:
        frame = frame.assign(design="")
    x_title, x_factor = _sweep_x(failure)

    measures = [(BIAS_MEASURE, "bias_pct", 1.0)]
    if show_fpr:
        measures.append((FPR_MEASURE, "false_positive_rate", 100.0))

    parts: list[pd.DataFrame] = []
    for measure, col, factor in measures:
        sub = _finite(frame, ["intensity", col])
        parts.append(
            pd.DataFrame(
                {
                    "design": sub["design"].map(lambda d: _label(design_labels, d)),
                    "intensity": sub["intensity"].astype(float) * x_factor,
                    "measure": measure,
                    "value": sub[col].astype(float) * factor,
                }
            )
        )
    data = pd.concat(parts, ignore_index=True)

    domain, colors = _design_scale(list(frame["design"].unique()), design_labels)
    y_title = f"{BIAS_MEASURE} / {FPR_MEASURE}" if show_fpr else BIAS_MEASURE
    x_values = sorted(data["intensity"].unique().tolist())

    encoding: dict[str, Any] = {
        "x": alt.X(
            "intensity:Q",
            axis=_axis(x_title, values=x_values, grid=False),
            scale=alt.Scale(zero=False, nice=False),
        ),
        "y": alt.Y("value:Q", axis=_axis(y_title)),
        "color": alt.Color(
            "design:N",
            scale=alt.Scale(domain=domain, range=colors),
            legend=alt.Legend(title="Design"),
        ),
    }
    if show_fpr:
        measure_domain = [BIAS_MEASURE, FPR_MEASURE]
        encoding["strokeDash"] = alt.StrokeDash(
            "measure:N",
            scale=alt.Scale(
                domain=measure_domain, range=[_MEASURE_DASH[m] for m in measure_domain]
            ),
            # No legend here: a dash-only legend renders the same symbol for
            # both measures; the app explains "solid = bias, dashed = rate".
            legend=None,
        )
    else:
        encoding["detail"] = alt.Detail("measure:N")

    tooltip = [
        alt.Tooltip("design:N", title="Design"),
        alt.Tooltip("measure:N", title="Measure"),
        alt.Tooltip("intensity:Q", title=x_title, format=".0f"),
        alt.Tooltip("value:Q", title="Value", format=".1f"),
    ]
    base = alt.Chart(data).encode(**encoding)
    lines = base.mark_line(strokeWidth=_LINE_WIDTH)
    points = base.mark_point(filled=True, size=_POINT_SIZE, opacity=1).encode(tooltip=tooltip)
    return alt.layer(_zero_rule(y_title), lines, points)


def block_length_chart(
    block_table: pd.DataFrame,
    best_block_days: int | None = None,
    show_fpr: bool = False,
) -> alt.LayerChart:
    """Switchback carryover bias (and optionally FPR) by block length."""
    measures = [(BIAS_MEASURE, "bias_pct", 1.0)]
    if show_fpr:
        measures.append((FPR_MEASURE, "false_positive_rate", 100.0))

    parts: list[pd.DataFrame] = []
    for measure, col, factor in measures:
        sub = _finite(block_table, ["block_days", col])
        parts.append(
            pd.DataFrame(
                {
                    "block_days": sub["block_days"].astype(float),
                    "measure": measure,
                    "value": sub[col].astype(float) * factor,
                }
            )
        )
    data = pd.concat(parts, ignore_index=True)

    measure_domain = [m for m, _, _ in measures]
    x_values = sorted(data["block_days"].unique().tolist())
    if best_block_days is not None and float(best_block_days) not in x_values:
        x_values = sorted([*x_values, float(best_block_days)])
    y_title = f"{BIAS_MEASURE} / {FPR_MEASURE}" if show_fpr else BIAS_MEASURE

    x_enc = alt.X(
        "block_days:Q",
        axis=_axis("Block length (days)", values=x_values, format="d", grid=False),
        scale=alt.Scale(zero=False, nice=False),
    )
    base = alt.Chart(data).encode(
        x=x_enc,
        y=alt.Y("value:Q", axis=_axis(y_title)),
        color=alt.Color(
            "measure:N",
            scale=alt.Scale(
                domain=measure_domain, range=[_MEASURE_COLOR[m] for m in measure_domain]
            ),
            legend=alt.Legend(title="Measure"),
        ),
        strokeDash=alt.StrokeDash(
            "measure:N",
            scale=alt.Scale(
                domain=measure_domain, range=[_MEASURE_DASH[m] for m in measure_domain]
            ),
            legend=None,
        ),
    )
    tooltip = [
        alt.Tooltip("measure:N", title="Measure"),
        alt.Tooltip("block_days:Q", title="Block length (days)", format="d"),
        alt.Tooltip("value:Q", title="Value", format=".1f"),
    ]
    lines = base.mark_line(strokeWidth=_LINE_WIDTH)
    points = base.mark_point(filled=True, size=_POINT_SIZE, opacity=1).encode(tooltip=tooltip)

    layers: list[alt.Chart] = [_zero_rule(y_title), lines, points]
    if best_block_days is not None:
        marker = pd.DataFrame({"block_days": [float(best_block_days)], "label": ["Recommended"]})
        rule = (
            alt.Chart(marker)
            .mark_rule(color=_ZERO_RULE_COLOR, strokeWidth=1, strokeDash=[3, 3])
            .encode(x="block_days:Q")
        )
        # Put the label on the inside of the plot: right-aligned when the rule
        # sits at the right edge (e.g. the usual 7-day recommendation), so it
        # never runs off the plot or into the legend.
        at_right_edge = bool(x_values) and float(best_block_days) >= max(x_values)
        align = "right" if at_right_edge else "left"
        dx = -4 if at_right_edge else 4
        text = (
            alt.Chart(marker)
            .mark_text(align=align, baseline="top", dx=dx, dy=4, color=_TEXT_COLOR)
            .encode(x="block_days:Q", y=alt.value(0), text="label:N")
        )
        layers += [rule, text]
    return alt.layer(*layers)
