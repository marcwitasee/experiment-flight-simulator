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
        if layer["mark"]["type"] == "rule" and "x" in layer.get("encoding", {})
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
