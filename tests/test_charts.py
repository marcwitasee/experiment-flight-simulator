"""Offline unit tests for the "Show the math" Altair charts."""

import json
import math

import altair as alt
import pandas as pd
import pytest

from experiment_flight_sim.charts import (
    AQUA,
    BLUE,
    FPR_MEASURE,
    NOISE_TOOLTIP_TITLE,
    ORANGE,
    RAW_METRICS,
    UNKNOWN_DESIGN_COLOR,
    YELLOW,
    block_length_chart,
    raw_results_chart,
    sweep_chart,
)

NAN = float("nan")
DESIGN_LABELS = {"user_level": "User-level A/B", "switchback": "Switchback", "geo": "Geo"}
FAILURE_LABELS = {"none": "No failure", "spillover": "Spillover", "peeking": "Peeking"}


def _spec(chart: alt.TopLevelMixin) -> dict:
    return json.loads(chart.to_json())


def _datasets(spec: dict) -> list[list[dict]]:
    return list(spec.get("datasets", {}).values())


def _layer_data(spec: dict, layer: dict) -> list[dict]:
    name = layer.get("data", {}).get("name") or spec.get("data", {}).get("name")
    return spec["datasets"][name]


def _main_layer(spec: dict, mark: str) -> dict:
    for layer in spec["layer"]:
        mark_type = layer["mark"]["type"] if isinstance(layer["mark"], dict) else layer["mark"]
        if mark_type == mark:
            return layer
    raise AssertionError(f"no {mark} layer")


@pytest.fixture
def results() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "design": ["user_level", "switchback", "user_level", "geo"],
            "failure": ["none", "none", "spillover", "spillover"],
            "bias_pct": [1.5, -0.5, 20.0, NAN],
            "false_positive_rate": [0.05, 0.06, 0.30, NAN],
            "power": [0.8, 0.7, 0.9, NAN],
            "ci_coverage": [0.95, 0.94, 0.60, NAN],
            "note": ["", "", "", "stub: not run"],
        }
    )


@pytest.fixture
def sweeps() -> pd.DataFrame:
    rows = []
    for design in ("user_level", "geo"):
        for i, share in enumerate((0.05, 0.25, 0.75)):
            rows.append(
                dict(
                    design=design,
                    failure="spillover",
                    intensity=share,
                    bias_pct=5.0 * (i + 1),
                    false_positive_rate=0.05 + 0.1 * i,
                    power=0.8,
                    ci_coverage=0.9,
                    breaks=i == 2,
                    reasons="",
                    note="",
                )
            )
    for looks in (1, 3, 5):
        rows.append(
            dict(
                design="user_level",
                failure="peeking",
                intensity=looks,
                bias_pct=0.0,
                false_positive_rate=0.05 * looks,
                power=0.8,
                ci_coverage=0.95,
                breaks=False,
                reasons="",
                note="",
            )
        )
    rows.append(
        dict(
            design="geo",
            failure="peeking",
            intensity=3,
            bias_pct=NAN,
            false_positive_rate=NAN,
            power=NAN,
            ci_coverage=NAN,
            breaks=False,
            reasons="",
            note="stub",
        )
    )
    return pd.DataFrame(rows)


@pytest.fixture
def block_table() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "block_days": [1, 2, 3, 7],
            "bias_pct": [30.0, 15.0, 8.0, 2.0],
            "false_positive_rate": [0.4, 0.2, 0.1, 0.06],
            "power": [0.9, 0.85, 0.8, 0.6],
            "ci_coverage": [0.5, 0.7, 0.85, 0.94],
            "sd_estimate": [1.0, 1.1, 1.2, 1.5],
            "true_effect": [0.02] * 4,
            "note": [""] * 4,
        }
    )


def test_raw_metrics_keys():
    assert list(RAW_METRICS) == ["bias_pct", "false_positive_rate", "power", "ci_coverage"]


def test_raw_bias_values_and_labels(results):
    spec = _spec(
        raw_results_chart(results, design_labels=DESIGN_LABELS, failure_labels=FAILURE_LABELS)
    )
    bars = _main_layer(spec, "bar")
    assert bars["mark"]["cornerRadiusEnd"] == 4
    assert bars["encoding"]["y"]["axis"]["title"] == "Bias %"
    rows = _layer_data(spec, bars)
    # NaN stub row dropped.
    assert len(rows) == 3
    assert {r["design"] for r in rows} == {"User-level A/B", "Switchback"}
    assert {r["failure"] for r in rows} == {"No failure", "Spillover"}
    assert sorted(r["value"] for r in rows) == [-0.5, 1.5, 20.0]
    assert {t["title"] for t in bars["encoding"]["tooltip"]} >= {"Design", "Failure mode"}


@pytest.mark.parametrize(
    ("metric", "title", "expected"),
    [
        ("false_positive_rate", "False-positive rate (%)", [5.0, 6.0, 30.0]),
        ("power", "Power (%)", [70.0, 80.0, 90.0]),
        ("ci_coverage", "Coverage (%)", [60.0, 94.0, 95.0]),
    ],
)
def test_raw_rate_metrics_are_percent(results, metric, title, expected):
    spec = _spec(raw_results_chart(results, metric=metric))
    bars = _main_layer(spec, "bar")
    assert bars["encoding"]["y"]["axis"]["title"] == title
    values = sorted(r["value"] for r in _layer_data(spec, bars))
    assert values == pytest.approx(expected)


def test_raw_unknown_metric_raises(results):
    with pytest.raises(ValueError):
        raw_results_chart(results, metric="mde")


def test_design_colors_stable_regardless_of_present_designs(results):
    full = _main_layer(_spec(raw_results_chart(results)), "bar")["encoding"]["color"]["scale"]
    # Only the designs actually plotted get a legend entry (geo has no finite
    # row here, so it is not in the chart).
    assert full["domain"] == ["user_level", "switchback"]
    assert full["range"] == [BLUE, ORANGE]
    # A design keeps its colour when it is the only one on the chart.
    only_switchback = results[results["design"] == "switchback"]
    sub = _main_layer(_spec(raw_results_chart(only_switchback)), "bar")["encoding"][
        "color"
    ]["scale"]
    assert sub["domain"] == ["switchback"]
    assert sub["range"] == [ORANGE]


def test_all_four_designs_keep_fixed_order_and_colors():
    frame = pd.DataFrame(
        {
            "design": ["cuped", "geo", "switchback", "user_level"],
            "failure": ["none"] * 4,
            "bias_pct": [1.0, 2.0, 3.0, 4.0],
        }
    )
    scale = _main_layer(_spec(raw_results_chart(frame)), "bar")["encoding"]["color"]["scale"]
    assert scale["domain"] == ["user_level", "switchback", "geo", "cuped"]
    assert scale["range"] == [BLUE, ORANGE, AQUA, YELLOW]


def test_unknown_design_gets_violet(results):
    extra = pd.concat(
        [results, pd.DataFrame([{"design": "mystery", "failure": "none", "bias_pct": 3.0}])]
    )
    scale = _main_layer(_spec(raw_results_chart(extra)), "bar")["encoding"]["color"]["scale"]
    assert scale["domain"][-1] == "mystery"
    assert scale["range"][-1] == UNKNOWN_DESIGN_COLOR


def test_design_labels_applied_to_color_domain(results):
    spec = _spec(raw_results_chart(results, design_labels=DESIGN_LABELS))
    domain = _main_layer(spec, "bar")["encoding"]["color"]["scale"]["domain"]
    assert domain == ["User-level A/B", "Switchback"]


def test_sweep_bias_only(sweeps):
    spec = _spec(sweep_chart(sweeps, "spillover", design_labels=DESIGN_LABELS))
    line = _main_layer(spec, "line")
    assert line["mark"]["strokeWidth"] == 2
    assert "strokeDash" not in line["encoding"]
    assert line["encoding"]["y"]["axis"]["title"] == "Bias %"
    assert line["encoding"]["x"]["axis"]["title"] == "Share (%)"
    rows = _layer_data(spec, line)
    assert {r["measure"] for r in rows} == {"Bias %"}
    assert sorted({r["intensity"] for r in rows}) == pytest.approx([5.0, 25.0, 75.0])
    assert len(rows) == 6
    point = _main_layer(spec, "point")
    assert point["mark"]["size"] >= 64
    assert "tooltip" in point["encoding"]


def test_sweep_show_fpr_adds_dashed_measure(sweeps):
    spec = _spec(sweep_chart(sweeps, "spillover", show_fpr=True))
    line = _main_layer(spec, "line")
    dash = line["encoding"]["strokeDash"]
    assert dash["field"] == "measure"
    assert dash["scale"]["domain"] == ["Bias %", FPR_MEASURE]
    # No dash-only legend (it would show the same symbol for both measures);
    # the app captions "solid = bias, dashed = false-positive rate".
    assert dash.get("legend") is None
    # Colour still means design.
    assert line["encoding"]["color"]["field"] == "design"
    rows = _layer_data(spec, line)
    assert {r["measure"] for r in rows} == {"Bias %", FPR_MEASURE}
    fpr = sorted(r["value"] for r in rows if r["measure"] == FPR_MEASURE)
    assert fpr == pytest.approx([5.0, 5.0, 15.0, 15.0, 25.0, 25.0])


def test_sweep_peeking_x_is_looks_and_nan_dropped(sweeps):
    spec = _spec(sweep_chart(sweeps, "peeking"))
    line = _main_layer(spec, "line")
    assert line["encoding"]["x"]["axis"]["title"] == "Number of looks"
    rows = _layer_data(spec, line)
    assert sorted(r["intensity"] for r in rows) == [1, 3, 5]
    assert {r["design"] for r in rows} == {"user_level"}


def test_sweep_has_zero_rule(sweeps):
    spec = _spec(sweep_chart(sweeps, "spillover"))
    rule = _main_layer(spec, "rule")
    assert _layer_data(spec, rule) == [{"value": 0.0}]


def test_block_chart_default(block_table):
    spec = _spec(block_length_chart(block_table))
    line = _main_layer(spec, "line")
    assert line["encoding"]["x"]["axis"]["title"] == "Block length (days)"
    assert line["encoding"]["x"]["axis"]["values"] == [1, 2, 3, 7]
    assert line["encoding"]["color"]["field"] == "measure"
    assert line["encoding"]["color"]["scale"]["domain"] == ["Bias %"]
    rows = _layer_data(spec, line)
    assert [r["value"] for r in rows] == [30.0, 15.0, 8.0, 2.0]
    assert not any(
        layer["mark"]["type"] == "text"
        for layer in spec["layer"]
        if isinstance(layer["mark"], dict)
    )


def test_block_chart_recommended_rule_and_fpr(block_table):
    spec = _spec(block_length_chart(block_table, best_block_days=3, show_fpr=True))
    line = _main_layer(spec, "line")
    assert line["encoding"]["color"]["scale"]["domain"] == ["Bias %", FPR_MEASURE]
    assert line["encoding"]["color"]["scale"]["range"] == [BLUE, ORANGE]
    assert line["encoding"]["strokeDash"]["field"] == "measure"
    fpr = [r["value"] for r in _layer_data(spec, line) if r["measure"] == FPR_MEASURE]
    assert fpr == pytest.approx([40.0, 20.0, 10.0, 6.0])

    text = _main_layer(spec, "text")
    assert _layer_data(spec, text)[0]["label"] == "Recommended"
    vertical = [
        layer
        for layer in spec["layer"]
        if layer["mark"]["type"] == "rule"
        and "x" in layer.get("encoding", {})
        and "y" not in layer.get("encoding", {})
    ]
    assert len(vertical) == 1
    assert _layer_data(spec, vertical[0])[0]["block_days"] == 3


@pytest.mark.parametrize("builder", ["raw", "sweep", "block"])
def test_empty_and_one_row_inputs(builder, results, sweeps, block_table):
    frames = {"raw": results, "sweep": sweeps, "block": block_table}
    frame = frames[builder]
    for sample in (frame.iloc[0:0], frame.iloc[0:1]):
        if builder == "raw":
            chart = raw_results_chart(sample)
        elif builder == "sweep":
            chart = sweep_chart(sample, "spillover", show_fpr=True)
        else:
            chart = block_length_chart(sample, best_block_days=2, show_fpr=True)
        spec = _spec(chart)
        assert "layer" in spec
        assert "width" not in spec
        for rows in _datasets(spec):
            for row in rows:
                for value in row.values():
                    if isinstance(value, float):
                        assert math.isfinite(value)


# ---- Monte Carlo noise bars (±2 standard errors) ----
#
# Shared sample frames: with n_runs=100 (sqrt = 10) and true_effect 0.05:
#   sd 0.05 -> SE 10% -> half-width 20;  sd 0.10 -> SE 20% -> half-width 40.
#   Binomial FPR half-widths: p=0.05 -> 4.3589;  p=0.25 -> 8.6603.


def _noise_layers(spec: dict) -> list[dict]:
    """The noise-rule layers: vertical rules with a y/y2 interval."""
    return [
        layer
        for layer in spec["layer"]
        if layer["mark"]["type"] == "rule" and "y2" in layer.get("encoding", {})
    ]


def _half_p(rate: float, n_runs: int) -> float:
    return 200.0 * math.sqrt(rate * (1.0 - rate) / n_runs)


@pytest.fixture
def noise_frames() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    results = pd.DataFrame(
        {
            "design": ["user_level", "geo", "switchback"],
            "failure": ["none", "none", "none"],
            "bias_pct": [10.0, 5.0, 1.0],
            "sd_estimate": [0.05, 0.10, NAN],
            "true_effect": [0.05, 0.05, 0.05],
        }
    )
    sweeps = pd.DataFrame(
        {
            "design": ["geo", "geo"],
            "failure": ["spillover", "spillover"],
            "intensity": [0.25, 0.75],
            "bias_pct": [10.0, 30.0],
            "false_positive_rate": [0.05, 0.25],
            "sd_estimate": [0.05, 0.10],
            "true_effect": [0.05, 0.05],
        }
    )
    block = pd.DataFrame(
        {
            "block_days": [1, 7],
            "bias_pct": [30.0, 2.0],
            "false_positive_rate": [0.25, 0.05],
            "sd_estimate": [0.05, 0.10],
            "true_effect": [0.05, 0.05],
        }
    )
    return results, sweeps, block


def test_raw_bias_noise_bars_match_monte_carlo_se(noise_frames):
    results, _, _ = noise_frames
    spec = _spec(raw_results_chart(results, n_runs=100))
    noise = _noise_layers(spec)
    assert len(noise) == 1
    mark = noise[0]["mark"]
    assert 1 <= mark["strokeWidth"] <= 1.5
    # On bars the rule is a fixed neutral colour drawn on top (in the bar's
    # own colour behind the bar, the part inside the bar would be hidden).
    assert "color" not in noise[0]["encoding"]
    assert mark["color"].startswith("#")
    assert 0 < mark["opacity"] < 1
    assert noise[0]["encoding"]["xOffset"]["field"] == "design"
    rows = {(r["design"], r["failure"]): r for r in _layer_data(spec, noise[0])}
    # The switchback row (missing sd_estimate) gets no rule.
    assert set(rows) == {("user_level", "none"), ("geo", "none")}
    ul = rows[("user_level", "none")]
    assert ul["half"] == pytest.approx(20.0)
    assert ul["lo"] == pytest.approx(-10.0)
    assert ul["hi"] == pytest.approx(30.0)
    geo = rows[("geo", "none")]
    assert geo["half"] == pytest.approx(40.0)
    assert geo["lo"] == pytest.approx(-35.0)
    assert geo["hi"] == pytest.approx(45.0)
    # The noise rules are drawn after (on top of) the bars; bars carry the tooltip.
    assert spec["layer"].index(noise[0]) > spec["layer"].index(_main_layer(spec, "bar"))
    bar_tooltips = {t["title"] for t in _main_layer(spec, "bar")["encoding"]["tooltip"]}
    assert NOISE_TOOLTIP_TITLE in bar_tooltips


def test_raw_rate_metric_uses_binomial_se():
    frame = pd.DataFrame(
        {
            "design": ["user_level", "user_level"],
            "failure": ["none", "spillover"],
            "false_positive_rate": [0.05, 0.25],
        }
    )
    spec = _spec(raw_results_chart(frame, metric="false_positive_rate", n_runs=100))
    rows = {(r["design"], r["failure"]): r for r in _layer_data(spec, _noise_layers(spec)[0])}
    assert rows[("user_level", "none")]["half"] == pytest.approx(_half_p(0.05, 100))
    assert rows[("user_level", "spillover")]["half"] == pytest.approx(_half_p(0.25, 100))
    assert rows[("user_level", "spillover")]["lo"] == pytest.approx(25.0 - _half_p(0.25, 100))


def test_raw_missing_or_zero_inputs_get_no_bar():
    frame = pd.DataFrame(
        {
            "design": ["a", "b", "c", "d"],
            "failure": ["none"] * 4,
            "bias_pct": [1.0, 2.0, 3.0, 4.0],
            "sd_estimate": [NAN, 0.05, 0.05, 0.05],
            "true_effect": [0.05, 0.0, NAN, float("inf")],
        }
    )
    for results in (frame, frame.drop(columns=["sd_estimate", "true_effect"])):
        spec = _spec(raw_results_chart(results, n_runs=100))
        assert len(_noise_layers(spec)) == 1
        assert _layer_data(spec, _noise_layers(spec)[0]) == []
    # Non-positive n_runs disables the bars rather than crashing.
    spec = _spec(raw_results_chart(frame, n_runs=0))
    assert _layer_data(spec, _noise_layers(spec)[0]) == []


def test_n_runs_scales_bar_width_and_defaults_to_200(noise_frames):
    results, sweeps, block = noise_frames

    def raw_half(n_runs):
        spec = _spec(raw_results_chart(results, n_runs=n_runs))
        rows = {(r["design"], r["failure"]): r for r in _layer_data(spec, _noise_layers(spec)[0])}
        return rows[("user_level", "none")]["half"]

    assert raw_half(100) == pytest.approx(20.0)
    assert raw_half(400) == pytest.approx(10.0)  # 4x runs -> half the noise bar
    assert raw_half(25) == pytest.approx(40.0)
    assert raw_half(200) == pytest.approx(20.0 / math.sqrt(2))

    # Default n_runs is 200 for all three builders (backward compatible).
    assert _spec(raw_results_chart(results)) == _spec(raw_results_chart(results, n_runs=200))
    _, sweeps_frame, _ = noise_frames
    assert _spec(sweep_chart(sweeps_frame, "spillover")) == _spec(
        sweep_chart(sweeps_frame, "spillover", n_runs=200)
    )
    assert _spec(block_length_chart(block)) == _spec(block_length_chart(block, n_runs=200))


def test_sweep_noise_bars_bias_and_fpr(noise_frames):
    _, sweeps, _ = noise_frames
    spec = _spec(sweep_chart(sweeps, "spillover", show_fpr=True, n_runs=100))
    noise = _noise_layers(spec)
    assert len(noise) == 1
    assert noise[0]["mark"]["strokeWidth"] == pytest.approx(1.25)
    assert noise[0]["mark"]["opacity"] == pytest.approx(0.5)
    # Solid rules for both measures, one per (design, measure) series, in the
    # design colour with the same legend as the lines (a null legend on any
    # layer would drop the shared Design legend).
    assert "strokeDash" not in noise[0]["encoding"]
    assert noise[0]["encoding"]["detail"]["field"] == "measure"
    color = noise[0]["encoding"]["color"]
    assert color["field"] == "design"
    assert color["scale"]["range"] == [AQUA]
    assert color["legend"] == _main_layer(spec, "line")["encoding"]["color"]["legend"]
    rows = {(r["measure"], r["intensity"]): r for r in _layer_data(spec, noise[0])}
    bias = sorted((r for (m, _), r in rows.items() if m == "Bias %"), key=lambda r: r["intensity"])
    assert [r["half"] for r in bias] == pytest.approx([20.0, 40.0])
    assert [r["lo"] for r in bias] == pytest.approx([-10.0, -10.0])
    assert [r["hi"] for r in bias] == pytest.approx([30.0, 70.0])
    fpr_5 = rows[(FPR_MEASURE, 25.0)]
    assert fpr_5["half"] == pytest.approx(_half_p(0.05, 100))
    assert fpr_5["lo"] == pytest.approx(5.0 - _half_p(0.05, 100))
    fpr_25 = rows[(FPR_MEASURE, 75.0)]
    assert fpr_25["half"] == pytest.approx(_half_p(0.25, 100))
    assert fpr_25["hi"] == pytest.approx(25.0 + _half_p(0.25, 100))
    # Behind the lines and points; the point tooltip carries the interval.
    assert spec["layer"].index(noise[0]) < spec["layer"].index(_main_layer(spec, "line"))
    assert spec["layer"].index(noise[0]) < spec["layer"].index(_main_layer(spec, "point"))
    point_tooltips = {t["title"] for t in _main_layer(spec, "point")["encoding"]["tooltip"]}
    assert NOISE_TOOLTIP_TITLE in point_tooltips


def test_sweep_bias_only_without_sd_columns_gets_no_bar(sweeps):
    # The default sweeps fixture has no sd_estimate/true_effect columns:
    # bias rows get no rule, FPR rows still use the binomial SE.
    spec = _spec(sweep_chart(sweeps, "spillover", show_fpr=True, n_runs=100))
    rows = _layer_data(spec, _noise_layers(spec)[0])
    assert {r["measure"] for r in rows} == {FPR_MEASURE}
    spec_bias_only = _spec(sweep_chart(sweeps, "spillover"))
    assert _layer_data(spec_bias_only, _noise_layers(spec_bias_only)[0]) == []


def test_block_noise_bars_bias_and_fpr(noise_frames):
    _, _, block = noise_frames
    spec = _spec(block_length_chart(block, best_block_days=7, show_fpr=True, n_runs=100))
    noise = _noise_layers(spec)
    assert len(noise) == 1
    assert noise[0]["mark"]["strokeWidth"] == pytest.approx(1.25)
    assert noise[0]["mark"]["opacity"] == pytest.approx(0.5)
    assert noise[0]["encoding"]["color"]["scale"]["range"] == [BLUE, ORANGE]
    assert noise[0]["encoding"]["detail"]["field"] == "measure"
    rows = {(r["measure"], r["block_days"]): r for r in _layer_data(spec, noise[0])}
    bias1 = rows[("Bias %", 1.0)]
    assert (bias1["half"], bias1["lo"], bias1["hi"]) == pytest.approx((20.0, 10.0, 50.0))
    bias7 = rows[("Bias %", 7.0)]
    assert (bias7["half"], bias7["lo"], bias7["hi"]) == pytest.approx((40.0, -38.0, 42.0))
    fpr1 = rows[(FPR_MEASURE, 1.0)]
    assert fpr1["half"] == pytest.approx(_half_p(0.25, 100))
    assert fpr1["hi"] == pytest.approx(25.0 + _half_p(0.25, 100))
    fpr7 = rows[(FPR_MEASURE, 7.0)]
    assert fpr7["lo"] == pytest.approx(5.0 - _half_p(0.05, 100))
    assert spec["layer"].index(noise[0]) < spec["layer"].index(_main_layer(spec, "point"))
    point_tooltips = {t["title"] for t in _main_layer(spec, "point")["encoding"]["tooltip"]}
    assert NOISE_TOOLTIP_TITLE in point_tooltips


def test_block_legend_renders_line_symbols_not_blobs(noise_frames):
    _, _, block = noise_frames
    spec = _spec(block_length_chart(block, show_fpr=True))
    line = _main_layer(spec, "line")
    legend = line["encoding"]["color"]["legend"]
    # Line symbols (Vega merges the shared-field strokeDash scale in, so FPR
    # shows dashed) at full opacity, instead of the default circle blob.
    assert legend["symbolType"] == "stroke"
    assert legend["symbolOpacity"] == 1
    # No second dash-only legend is emitted.
    assert line["encoding"]["strokeDash"].get("legend") is None


@pytest.mark.parametrize("builder", ["raw", "sweep", "block"])
def test_no_layer_suppresses_the_shared_legend(builder, noise_frames):
    # Regression guard: in a layered chart a ``legend: null`` on any layer's
    # colour channel removes the legend for the whole chart.
    results, sweeps, block = noise_frames
    if builder == "raw":
        spec = _spec(raw_results_chart(results))
    elif builder == "sweep":
        spec = _spec(sweep_chart(sweeps, "spillover", show_fpr=True))
    else:
        spec = _spec(block_length_chart(block, show_fpr=True))
    encodings = [layer.get("encoding", {}) for layer in spec["layer"]]
    colors = [enc["color"] for enc in encodings if "color" in enc]
    assert colors
    assert all(c.get("legend", {}) is not None for c in colors)


def test_y_axis_follows_the_estimates_not_the_noise_bars():
    frame = pd.DataFrame(
        {
            "design": ["geo", "user_level"],
            "failure": ["none", "none"],
            "bias_pct": [-20.0, 1.0],
            "sd_estimate": [0.30, 0.01],
            "true_effect": [0.03, 0.03],
        }
    )
    spec = _spec(raw_results_chart(frame))
    bars = _main_layer(spec, "bar")
    lo, hi = bars["encoding"]["y"]["scale"]["domain"]
    # Estimates span -20..0 (0 always included); padded, but nowhere near the
    # geo noise bar (about ±420 points at 200 runs).
    assert -40 < lo < -20 and 0 < hi < 15
    rules = [layer for layer in spec["layer"] if layer["mark"]["type"] == "rule"]
    assert all(layer["mark"].get("clip") for layer in rules)
    assert not bars["mark"].get("clip")


def test_sweep_x_axis_labels_are_whole_numbers(sweeps):
    spec = _spec(sweep_chart(sweeps, "peeking"))
    line = _main_layer(spec, "line")
    assert line["encoding"]["x"]["axis"]["format"] == "~g"
