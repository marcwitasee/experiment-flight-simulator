"""Unit tests for the design x failure matrix (matrix.py)."""

import pandas as pd

from experiment_flight_sim.matrix import (
    build_matrix,
    cell_status_and_text,
    design_label,
    failure_label,
    render_matrix_html,
    render_srm_bar,
    srm_bar_text,
)

PASS_ROW = {
    "bias_pct": 0.5,
    "false_positive_rate": 0.05,
    "ci_coverage": 0.95,
    "power": 0.9,
}


def _sweep(intensities, breaks):
    return pd.DataFrame(
        {
            "intensity": intensities,
            "breaks": breaks,
            "reasons": [["bias"] if b else [] for b in breaks],
        }
    )


def test_none_column_keeps_direct_logic():
    row = {
        "bias_pct": -27.17,
        "false_positive_rate": 0.03,
        "ci_coverage": 0.825,
        "power": 0.725,
    }
    assert cell_status_and_text(row, None, "none") == ("red", "Underestimates by ~27%")
    low_power = {
        "bias_pct": 0.8,
        "false_positive_rate": 0.06,
        "ci_coverage": 0.96,
        "power": 0.10,
    }
    assert cell_status_and_text(low_power, None, "none") == (
        "green",
        "Holds up — low power (10%)",
    )
    assert cell_status_and_text({**low_power, "power": 0.95}, None, "none") == (
        "green",
        "Holds up",
    )


def test_red_mild_and_typical_headlines():
    row = {
        "bias_pct": -27.17,
        "false_positive_rate": 0.03,
        "ci_coverage": 0.825,
        "power": 0.725,
    }
    mild = _sweep([0.05, 0.1, 0.2], [True, True, True])
    assert cell_status_and_text(row, mild, "spillover") == (
        "red",
        "Breaks even when the problem is mild\n"
        "~27% low · breaks once 5% of the lift leaks",
    )
    typical = _sweep([0.05, 0.1, 0.2, 0.3], [False, True, True, True])
    assert cell_status_and_text(row, typical, "spillover") == (
        "red",
        "Breaks at typical levels\n~27% low · breaks once 10% of the lift leaks",
    )


def test_red_peeking_and_carryover_plain_units():
    peek_row = {
        "bias_pct": 1.9,
        "false_positive_rate": 0.145,
        "ci_coverage": 0.945,
        "power": 0.965,
    }
    peek_sweep = _sweep([2, 4, 7], [True, True, True])
    assert cell_status_and_text(peek_row, peek_sweep, "peeking") == (
        "red",
        "Breaks even when the problem is mild\n"
        "fake wins 15% of the time · breaks after 2 looks",
    )
    carry_row = {
        "bias_pct": -34.59,
        "false_positive_rate": 0.05,
        "ci_coverage": 0.48,
        "power": 0.97,
    }
    carry_sweep = _sweep([0.25, 0.5, 0.75], [True, True, True])
    assert cell_status_and_text(carry_row, carry_sweep, "carryover") == (
        "red",
        "Breaks even when the problem is mild\n"
        "~35% low · breaks once 25% of the effect lingers",
    )


def test_amber_holds_at_typical_breaks_when_severe():
    sweep = _sweep([0.05, 0.1, 0.2, 0.3, 0.5], [False, False, True, True, True])
    assert cell_status_and_text(PASS_ROW, sweep, "spillover") == (
        "amber",
        "Only breaks when the problem is severe\nbreaks once 20% of the lift leaks",
    )


def test_noisy_sweep_holds_at_typical_strength_and_names_the_noisy_point():
    sweep = _sweep([0.05, 0.1, 0.2, 0.3, 0.5], [False, True, False, False, False])
    status, text = cell_status_and_text(PASS_ROW, sweep, "spillover")
    assert (status, text) == (
        "amber",
        "Holds up at typical strength\none noisy failure at 10% of the lift leaks",
    )
    assert "severe" not in text.lower()
    # A noisy failure at a low level is still not called "severe".
    low = _sweep([0.05, 0.1, 0.2, 0.3, 0.5], [True, False, False, False, False])
    status, text = cell_status_and_text(PASS_ROW, low, "spillover")
    assert (status, text) == (
        "amber",
        "Holds up at typical strength\none noisy failure at 5% of the lift leaks",
    )
    assert "severe" not in text.lower()


def test_green_holds_at_every_level_tested():
    sweep = _sweep([0.05, 0.1, 0.2], [False, False, False])
    assert cell_status_and_text(PASS_ROW, sweep, "spillover") == (
        "green",
        "Holds up at every level tested",
    )


def test_cell_grey_for_missing_or_nan():
    assert cell_status_and_text(None, None, "spillover") == ("grey", "Couldn't simulate")
    nan_row = {
        "bias_pct": float("nan"),
        "false_positive_rate": 0.05,
        "ci_coverage": 0.95,
        "power": 0.9,
    }
    assert cell_status_and_text(nan_row, None, "spillover") == ("grey", "Couldn't simulate")


def test_plain_labels():
    assert design_label("user_level") == "Split customers 50/50"
    assert design_label("switchback", "city") == "Alternate cities over time"
    assert design_label("switchback", "store") == "Alternate stores over time"
    assert design_label("switchback") == "Alternate groups over time"
    assert failure_label("none") == "No problems"
    assert failure_label("spillover") == "Customers affect each other"
    assert failure_label("peeking") == "Checking results early"
    assert failure_label("carryover") == "Effect lingers"
    assert failure_label("srm") == "Some users never get the change"


def test_build_and_render_matrix():
    results = pd.DataFrame(
        [
            {"design": "user_level", "failure": "none", **PASS_ROW},
            {
                "design": "user_level",
                "failure": "spillover",
                "bias_pct": -27.2,
                "false_positive_rate": 0.03,
                "ci_coverage": 0.825,
                "power": 0.725,
            },
            {"design": "switchback", "failure": "none", **PASS_ROW},
            {
                "design": "switchback",
                "failure": "spillover",
                "bias_pct": float("nan"),
                "false_positive_rate": float("nan"),
                "ci_coverage": float("nan"),
                "power": float("nan"),
            },
        ]
    )
    matrix = build_matrix(
        results, None, ["user_level", "switchback"], ["none", "spillover"], group_label="city"
    )
    assert matrix["columns"] == ["No problems", "Customers affect each other"]
    assert matrix["rows"][0]["design_label"] == "Split customers 50/50"
    assert matrix["rows"][1]["design_label"] == "Alternate cities over time"
    statuses = [c["status"] for row in matrix["rows"] for c in row["cells"]]
    assert statuses == ["green", "red", "green", "grey"]
    html = render_matrix_html(matrix)
    assert 'class="matrix-cell red"' in html
    assert 'class="matrix-cell grey"' in html
    assert "Breaks at typical levels<br>~27% low" in html
    assert "Couldn't simulate" in html
    assert "Alternate cities over time" in html


def test_srm_bar_uses_average_overestimate_across_designs():
    results = pd.DataFrame(
        [
            {"design": "user_level", "failure": "srm", "bias_pct": 161.0},
            {"design": "switchback", "failure": "srm", "bias_pct": 159.0},
        ]
    )
    text = srm_bar_text(results, ["user_level", "switchback"])
    assert text is not None
    assert "Affects every design" in text
    assert "about 160% too high here" in text
    assert "check both groups are the same size" in text
    bar = render_srm_bar(text)
    assert 'class="srm-bar srm-bar-red"' in bar
    assert "about 160% too high here" in bar
    assert srm_bar_text(results[results["failure"] != "srm"], ["user_level"]) is None


def test_matrix_uses_theme_safe_colours():
    results = pd.DataFrame(
        [
            {"design": "user_level", "failure": "none", **PASS_ROW},
            {
                "design": "user_level",
                "failure": "spillover",
                "bias_pct": -27.2,
                "false_positive_rate": 0.03,
                "ci_coverage": 0.825,
                "power": 0.725,
            },
        ]
    )
    matrix = build_matrix(results, None, ["user_level"], ["none", "spillover"])
    html = render_matrix_html(matrix)
    # Labels inherit the page text colour; no dark-theme-only whites.
    assert "color:inherit" in html
    assert "#eee" not in html and "#ddd" not in html
    # Light fills with dark text for the cells.
    assert "background:#dcf5e3" in html and "color:#145a2a" in html  # green
    assert "background:#fde2e1" in html and "color:#8a1c1c" in html  # red
    bar = render_srm_bar("Affects every design")
    assert "background:#fde2e1" in bar and "color:#8a1c1c" in bar
    assert "#3a1414" not in bar
