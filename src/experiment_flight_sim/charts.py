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
- Thin vertical rules show the Monte Carlo noise: the plotted value +/- 2
  standard errors (see ``_bias_half_widths`` / ``_rate_half_widths``). On
  line charts they sit behind the points in the series colour; on the bar
  chart they sit on top in neutral grey. A design whose noise rule crosses
  0 may not be biased at all; rows without the inputs for an SE get no rule.
"""

import math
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

# Monte Carlo noise rules (+/- 2 SE): thin, semi-transparent, behind the marks.
_NOISE_RULE_WIDTH = 1.25
_NOISE_RULE_OPACITY = 0.5
NOISE_TOOLTIP_TITLE = "± (2 SE)"
_BAR_NOISE_RULE_COLOR = "#3b4048"
_BAR_NOISE_RULE_OPACITY = 0.7


def _bias_half_widths(frame: pd.DataFrame, n_runs: int) -> pd.Series:
    """Half-width of the noise bar for ``bias_pct`` rows: 2 * MC SE in %.

    ``SE = 100 * sd_estimate / (sqrt(n_runs) * |true_effect|)``, the standard
    error of the mean simulated estimate expressed as a percentage of the
    true effect (the same units as ``bias_pct``). Rows without finite
    ``sd_estimate`` / ``true_effect``, with a zero true effect, or with a
    non-positive ``n_runs`` get NaN (no bar).
    """
    nan_series = pd.Series(float("nan"), index=frame.index, dtype=float)
    if n_runs <= 0 or "sd_estimate" not in frame.columns:
        return nan_series
    if "true_effect" not in frame.columns:
        return nan_series
    sd = pd.to_numeric(frame["sd_estimate"], errors="coerce")
    effect = pd.to_numeric(frame["true_effect"], errors="coerce")
    finite_sd = sd.notna() & (sd.abs() < float("inf"))
    finite_effect = effect.notna() & (effect.abs() < float("inf")) & (effect != 0)
    ok = finite_sd & finite_effect
    se_pct = 100.0 * sd / (math.sqrt(n_runs) * effect.abs())
    return (2.0 * se_pct).where(ok)


def _rate_half_widths(rates: pd.Series, n_runs: int) -> pd.Series:
    """Half-width of the noise bar for a 0-1 rate: 2 * binomial SE in %.

    ``SE = 100 * sqrt(p * (1 - p) / n_runs)``. Non-finite or out-of-range
    rates and non-positive ``n_runs`` give NaN (no bar).
    """
    if n_runs <= 0:
        return pd.Series(float("nan"), index=rates.index, dtype=float)
    p = pd.to_numeric(rates, errors="coerce")
    ok = p.notna() & (p.abs() < float("inf")) & (p >= 0) & (p <= 1)
    variance = (p * (1.0 - p)).clip(lower=0.0) / n_runs
    return (200.0 * variance.pow(0.5)).where(ok)


def _add_noise_bounds(data: pd.DataFrame, half: pd.Series) -> pd.DataFrame:
    """Attach ``half``, ``lo`` and ``hi`` noise-bar columns to ``data``."""
    out = data.copy()
    out["half"] = half.to_numpy(dtype=float)
    out["lo"] = out["value"].astype(float) - out["half"]
    out["hi"] = out["value"].astype(float) + out["half"]
    return out


def _noise_rows(data: pd.DataFrame, extra_columns: list[str]) -> pd.DataFrame:
    """Rows that get a noise rule, keeping only the columns the rule needs."""
    half = data["half"]
    mask = half.notna() & (half.abs() < float("inf"))
    return data.loc[mask, ["lo", "hi", "half", *extra_columns]].reset_index(drop=True)


def _noise_rule_layer(
    data: pd.DataFrame,
    *,
    x: alt.X,
    color: alt.Color | None = None,
    extra_encoding: dict[str, Any] | None = None,
    opacity: float = _NOISE_RULE_OPACITY,
    mark_color: str | None = None,
) -> alt.Chart:
    """Thin, semi-transparent vertical rule from ``lo`` to ``hi``.

    ``color`` must be the same field and scale as the main marks and must not
    set ``legend=None``: in a layered chart a null legend on one layer removes
    the shared legend for every layer. Pass ``mark_color`` instead for a
    fixed (non-series) rule colour.
    """
    encoding: dict[str, Any] = {
        "x": x,
        "y": alt.Y("lo:Q"),
        "y2": alt.Y2("hi:Q"),
    }
    if color is not None:
        encoding["color"] = color
    if extra_encoding:
        encoding.update(extra_encoding)
    mark_kwargs: dict[str, Any] = {"strokeWidth": _NOISE_RULE_WIDTH, "opacity": opacity}
    if mark_color is not None:
        mark_kwargs["color"] = mark_color
    return alt.Chart(data).mark_rule(**mark_kwargs).encode(**encoding)


def _value_domain(values: pd.Series) -> list[float] | None:
    """Y-axis domain from the plotted values (and 0), not the noise bars.

    A very noisy design (geo with ~20 groups) has ±150-point noise bars; letting
    them set the axis squashes every real line flat. The axis follows the
    estimates instead and long noise bars are clipped at the plot edge, which
    still reads as "very noisy".
    """
    finite = pd.to_numeric(values, errors="coerce").dropna()
    finite = finite[finite.abs() < float("inf")]
    if finite.empty:
        return None
    lo = min(float(finite.min()), 0.0)
    hi = max(float(finite.max()), 0.0)
    span = max(hi - lo, 10.0)
    pad = 0.25 * span
    return [lo - pad, hi + pad]


def _clamp_y(chart: alt.LayerChart, domain: list[float] | None) -> alt.LayerChart:
    """Pin every layer's y scale to ``domain`` and clip marks to the plot."""
    if domain is None:
        return chart
    for layer in chart.layer:
        encoding = getattr(layer, "encoding", None)
        y = getattr(encoding, "y", alt.Undefined) if encoding is not None else alt.Undefined
        if y is not alt.Undefined and hasattr(y, "scale"):
            # The domain always includes 0, so bars keep their zero baseline.
            y.scale = alt.Scale(domain=domain, nice=False)
        mark = layer.mark
        mark_type = mark if isinstance(mark, str) else getattr(mark, "type", None)
        if mark_type in ("rule", "line", "point"):
            # Clip only the thin marks (long noise bars run to the plot edge).
            if isinstance(mark, str):
                layer.mark = alt.MarkDef(type=mark, clip=True)
            else:
                mark.clip = True
    return chart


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
    n_runs: int = 200,
) -> alt.LayerChart:
    """Grouped bars: one metric per failure mode, coloured by design.

    Noise rules (+/- 2 SE) are shown for ``bias_pct`` (Monte Carlo SE from
    ``sd_estimate`` and ``true_effect``) and for the rate metrics (binomial
    SE from the rate itself). ``n_runs`` is the number of simulated runs per
    cell.
    """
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
    if metric in _RATE_METRICS:
        half = _rate_half_widths(frame[metric], n_runs)
    else:
        half = _bias_half_widths(frame, n_runs)
    data = _add_noise_bounds(data, half)

    failure_keys = [str(f) for f in frame["failure"].unique()]
    ordered = [f for f in FAILURE_ORDER if f in failure_keys]
    ordered += sorted(f for f in failure_keys if f not in FAILURE_ORDER)
    failure_sort = [_label(failure_labels, f) for f in ordered]

    domain, colors = _design_scale(list(frame["design"].unique()), design_labels)
    title = _AXIS_TITLES[metric]
    color_scale = alt.Scale(domain=domain, range=colors)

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
                scale=color_scale,
                legend=alt.Legend(title="Design"),
            ),
            tooltip=[
                alt.Tooltip("design:N", title="Design"),
                alt.Tooltip("failure:N", title="Failure mode"),
                alt.Tooltip("value:Q", title=title, format=".1f"),
                alt.Tooltip("half:Q", title=NOISE_TOOLTIP_TITLE, format=".1f"),
            ],
        )
    )
    # On bars the noise rule is drawn on top in a neutral dark grey: in the
    # bar's own colour, behind the bar, the part of the interval inside the bar
    # would be invisible. Lines/points charts use the design colour, behind.
    noise = _noise_rule_layer(
        _noise_rows(data, ["design", "failure"]),
        x=alt.X("failure:N", sort=failure_sort),
        extra_encoding={"xOffset": alt.XOffset("design:N", sort=domain)},
        opacity=_BAR_NOISE_RULE_OPACITY,
        mark_color=_BAR_NOISE_RULE_COLOR,
    )
    return _clamp_y(alt.layer(bars, _zero_rule(title), noise), _value_domain(data["value"]))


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
    n_runs: int = 200,
) -> alt.LayerChart:
    """Lines of bias (and optionally false-positive rate) vs intensity.

    Noise rules (+/- 2 SE) sit behind the points: the Monte Carlo SE for the
    bias measure, the binomial SE for the false-positive rate.
    """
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
        part = pd.DataFrame(
            {
                "design": sub["design"].map(lambda d: _label(design_labels, d)),
                "intensity": sub["intensity"].astype(float) * x_factor,
                "measure": measure,
                "value": sub[col].astype(float) * factor,
            }
        )
        if col == "bias_pct":
            half = _bias_half_widths(sub, n_runs)
        else:
            half = _rate_half_widths(sub[col], n_runs)
        parts.append(_add_noise_bounds(part, half))
    data = pd.concat(parts, ignore_index=True)

    domain, colors = _design_scale(list(frame["design"].unique()), design_labels)
    color_scale = alt.Scale(domain=domain, range=colors)
    y_title = f"{BIAS_MEASURE} / {FPR_MEASURE}" if show_fpr else BIAS_MEASURE
    x_values = sorted(data["intensity"].unique().tolist())

    # symbolOpacity pins the legend to full strength (the semi-transparent
    # noise layer would otherwise fade the merged legend symbols).
    design_legend = alt.Legend(title="Design", symbolOpacity=1)
    x_enc = alt.X(
        "intensity:Q",
        # "~g" keeps whole numbers clean ("7", not "7.0") once other layers
        # share this axis.
        axis=_axis(x_title, values=x_values, format="~g", grid=False),
        scale=alt.Scale(zero=False, nice=False),
    )
    encoding: dict[str, Any] = {
        "x": x_enc,
        "y": alt.Y("value:Q", axis=_axis(y_title)),
        "color": alt.Color("design:N", scale=color_scale, legend=design_legend),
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
        alt.Tooltip("half:Q", title=NOISE_TOOLTIP_TITLE, format=".1f"),
    ]
    base = alt.Chart(data).encode(**encoding)
    lines = base.mark_line(strokeWidth=_LINE_WIDTH)
    points = base.mark_point(filled=True, size=_POINT_SIZE, opacity=1).encode(tooltip=tooltip)

    # Noise rules are solid for both measures (a dashed 1px rule is hard to
    # read); the colour channel matches the lines so the Design legend merges.
    noise = _noise_rule_layer(
        _noise_rows(data, ["design", "intensity", "measure"]),
        x=alt.X("intensity:Q", scale=alt.Scale(zero=False, nice=False)),
        color=alt.Color("design:N", scale=color_scale, legend=design_legend),
        extra_encoding={"detail": alt.Detail("measure:N")},
    )
    return _clamp_y(
        alt.layer(_zero_rule(y_title), noise, lines, points), _value_domain(data["value"])
    )


def block_length_chart(
    block_table: pd.DataFrame,
    best_block_days: int | None = None,
    show_fpr: bool = False,
    n_runs: int = 200,
) -> alt.LayerChart:
    """Switchback carryover bias (and optionally FPR) by block length.

    Noise rules (+/- 2 SE) sit behind the points: the Monte Carlo SE for the
    bias measure, the binomial SE for the false-positive rate.
    """
    measures = [(BIAS_MEASURE, "bias_pct", 1.0)]
    if show_fpr:
        measures.append((FPR_MEASURE, "false_positive_rate", 100.0))

    parts: list[pd.DataFrame] = []
    for measure, col, factor in measures:
        sub = _finite(block_table, ["block_days", col])
        part = pd.DataFrame(
            {
                "block_days": sub["block_days"].astype(float),
                "measure": measure,
                "value": sub[col].astype(float) * factor,
            }
        )
        if col == "bias_pct":
            half = _bias_half_widths(sub, n_runs)
        else:
            half = _rate_half_widths(sub[col], n_runs)
        parts.append(_add_noise_bounds(part, half))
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
    measure_scale = alt.Scale(
        domain=measure_domain, range=[_MEASURE_COLOR[m] for m in measure_domain]
    )
    dash_scale = alt.StrokeDash(
        "measure:N",
        scale=alt.Scale(domain=measure_domain, range=[_MEASURE_DASH[m] for m in measure_domain]),
        legend=None,
    )
    # Legend symbols: "stroke" draws a short line in each measure's colour
    # (solid for bias, dashed for FPR: Vega merges the strokeDash scale into
    # this legend because it shares the field) instead of the default filled
    # circle blob. symbolOpacity pins full strength; the semi-transparent
    # noise layer would otherwise fade the merged legend symbols.
    measure_legend = alt.Legend(title="Measure", symbolType="stroke", symbolOpacity=1)
    base = alt.Chart(data).encode(
        x=x_enc,
        y=alt.Y("value:Q", axis=_axis(y_title)),
        color=alt.Color("measure:N", scale=measure_scale, legend=measure_legend),
        strokeDash=dash_scale,
    )
    tooltip = [
        alt.Tooltip("measure:N", title="Measure"),
        alt.Tooltip("block_days:Q", title="Block length (days)", format="d"),
        alt.Tooltip("value:Q", title="Value", format=".1f"),
        alt.Tooltip("half:Q", title=NOISE_TOOLTIP_TITLE, format=".1f"),
    ]
    lines = base.mark_line(strokeWidth=_LINE_WIDTH)
    points = base.mark_point(filled=True, size=_POINT_SIZE, opacity=1).encode(tooltip=tooltip)
    noise = _noise_rule_layer(
        _noise_rows(data, ["block_days", "measure"]),
        x=alt.X("block_days:Q", scale=alt.Scale(zero=False, nice=False)),
        color=alt.Color("measure:N", scale=measure_scale, legend=measure_legend),
        extra_encoding={"detail": alt.Detail("measure:N")},
    )

    layers: list[alt.Chart] = [_zero_rule(y_title), noise, lines, points]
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
    return _clamp_y(alt.layer(*layers), _value_domain(data["value"]))
