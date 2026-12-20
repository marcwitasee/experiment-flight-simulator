"""Offline tests for the plain-language report (English and Spanish)."""

import pandas as pd
import pytest

from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.report import plain_report_markdown
from experiment_flight_sim.summary import crash_test_summary, guardrails

N_RUNS = 200


def grid_row(design, failure, power=0.92, note=""):
    return {
        "design": design, "failure": failure, "n_runs": N_RUNS, "true_effect": 0.03,
        "mean_estimate": 0.03, "bias_pct": 0.0, "false_positive_rate": 0.05,
        "power": power, "ci_coverage": 0.95, "sd_estimate": 0.01,
        "runtime_s": 0.1, "note": note,
    }


def sweep_row(design, failure, intensity, bias_pct=0.0, fpr=0.05, cov=0.95, note=""):
    return {
        "design": design, "failure": failure, "param": "knob",
        "intensity": float(intensity), "bias_pct": bias_pct,
        "false_positive_rate": fpr, "power": 0.9, "ci_coverage": cov,
        "breaks": False, "reasons": [], "note": note,
    }


def _inputs():
    grid = pd.DataFrame([
        grid_row("user_level", "none", power=0.95),
        grid_row("switchback", "none", power=0.88),
        grid_row("geo", "none", power=0.9),
    ])
    sweeps = pd.DataFrame([
        sweep_row("user_level", "spillover", 0.05, -30.0),
        sweep_row("user_level", "spillover", 0.5, -60.0),
        sweep_row("switchback", "spillover", 0.05, 0.0),
        sweep_row("switchback", "spillover", 0.5, 0.0),
        sweep_row("geo", "spillover", 0.05, 0.0),
        sweep_row("user_level", "carryover", 0.25, 0.0),
        sweep_row("user_level", "carryover", 0.75, 0.0),
        sweep_row("switchback", "carryover", 0.25, -34.0, 0.05, 0.48),
        sweep_row("switchback", "carryover", 0.5, -60.0, 0.05, 0.06),
        sweep_row("geo", "carryover", 0.25, 0.0),
        sweep_row("user_level", "peeking", 7, 1.9, 0.145, 0.945),
        sweep_row("switchback", "peeking", 7, -1.3, 0.180, 0.940),
    ])
    table = crash_test_summary(grid, sweeps, N_RUNS, best_block_days=7, group_label="city")
    guards = guardrails(dict(SIMULATION_DEFAULTS), sweeps, N_RUNS, design="switchback")
    context = {
        "business_type": "food delivery",
        "change": "raise the delivery fee by $0.50",
        "metric": "orders per customer",
        "metric_unit": "orders per week",
        "baseline": 2.1,
        "baseline_period": "week",
        "minimum_effect_pct": 3,
        "duration_days": 21,
        "n_users": 50000,
        "n_groups": 20,
        "group_label": "city",
        "interference": ["shared_supply"],
    }
    rec = {
        "design": "switchback",
        "title": "Take turns by city, switching every 7 days",
        "why": "Splitting people 50/50 would show only about 70% of the real effect.",
        "do": ["fix the end date in advance and don't stop early"],
        "check": "the split of cities is close to 50/50",
        "remaining_risks": ["peeking", "srm"],
    }
    designs = ["user_level", "switchback", "geo"]
    return context, rec, table, guards, designs


RAW_DESIGN_IDS = ("user_level", "cuped", "geo")


def _assert_no_raw_design_ids(text):
    for raw in RAW_DESIGN_IDS:
        assert raw not in text, raw


# ------------------------------------------------------------------- English
def test_english_report_has_all_sections_numbers_and_plain_names():
    context, rec, table, guards, designs = _inputs()
    text = plain_report_markdown(context, rec, table, guards, designs, best_block_days=7)
    assert text.startswith("# Plain-language experiment report")
    for heading in (
        "## Experiment",
        "## Our recommendation",
        "## Crash test",
        "## Guardrails",
        "## Remaining risks",
    ):
        assert heading in text
    # Experiment summary numbers and facts.
    assert "food delivery" in text and "raise the delivery fee by $0.50" in text
    assert "orders per customer (orders per week)" in text
    assert "2.1 per week" in text and "21 days" in text and "50000" in text
    assert "people share couriers, inventory or capacity" in text
    # Recommendation prose from the page.
    assert "**Take turns by city, switching every 7 days** (switchback, 7-day turns)" in text
    assert "Splitting people 50/50 would show only about 70% of the real effect." in text
    assert "- **Do:** fix the end date in advance and don't stop early" in text
    assert "- **Check before trusting results:** the split of cities is close to 50/50" in text
    # Crash test plain names, verdicts and numbers.
    assert "### Split people (standard A/B test)" in text
    assert "### Split whole cities (cluster test)" in text
    assert "✅ Works — catches a real effect of your size 95 times out of 100" in text
    assert "❌ Breaks at the smallest amount — even 5% leaking makes it misleading" in text
    assert "❌ Breaks with short turns — shorter turns than 7 days give a misleading answer" in text
    assert "✅ Never breaks — holds up at every amount of leaking we tested (up to 50%)" in text
    # The fix no longer carries raw design IDs.
    assert "Fix: take turns by city or split whole cities" in text
    assert "(switchback)" not in text and "(geo)" not in text
    # Guardrails and remaining risks.
    assert "1 in 6" in text and "160%" in text and "50/50" in text
    assert "- Stopping early when it looks good" in text
    assert "- Some people never get the change" in text
    _assert_no_raw_design_ids(text)


def test_english_report_handles_empty_remaining_risks_and_no_sweeps():
    context, rec, table, guards, designs = _inputs()
    rec = {**rec, "remaining_risks": []}
    text = plain_report_markdown(context, rec, table, guards, designs)
    assert "- None flagged." in text
    empty = crash_test_summary(pd.DataFrame(), pd.DataFrame(), N_RUNS)
    text = plain_report_markdown(context, rec, empty, guards, designs)
    assert "## Crash test" in text
    _assert_no_raw_design_ids(text)


# ------------------------------------------------------------------- Spanish
def test_spanish_report_is_spanish_with_numbers_and_no_english_leakage():
    context, rec, table, guards, designs = _inputs()
    text = plain_report_markdown(
        context, rec, table, guards, designs, best_block_days=7, lang="es"
    )
    assert text.startswith("# Informe del experimento en lenguaje sencillo")
    for heading in (
        "## Experimento",
        "## Nuestra recomendación",
        "## Prueba de fallos",
        "## Advertencias",
        "## Riesgos restantes",
    ):
        assert heading in text
    # Spanish design names and small print; the English group word is translated.
    assert "Dividir a las personas (prueba A/B estándar)" in text
    assert "Alternar por ciudad (switchback, turnos de 7 días)" in text
    assert "Dividir ciudades enteras (prueba por grupos (clústeres))" in text
    assert "Grupos: 20 ciudades" in text
    assert "por city" not in text
    assert "city" not in text
    # Spanish verdicts, headlines and details.
    assert "✅ Funciona — detecta un efecto real de tu tamaño 95 veces de cada 100" in text
    assert "❌ Falla desde la cantidad más pequeña — incluso 5% de filtración" in text
    assert "❌ Falla con turnos cortos — turnos más cortos que 7 días" in text
    assert "✅ Nunca falla — se mantiene confiable con cualquier cantidad de filtración" in text
    assert "Solución: cambia cada 7 días y salta el primer día de cada turno" in text
    assert "Solución: alternar por ciudad o dividir ciudades enteras" in text
    assert "región" not in text
    # Spanish recommendation generated from the crash table and guardrails.
    assert "**Alternar por ciudad** (switchback, turnos de 7 días)" in text
    assert "Elegimos Alternar por ciudad porque detecta un efecto real de tu tamaño 88" in text
    assert "Haz esto:" in text and "Antes de confiar en los resultados:" in text
    assert "revisa que la división de ciudades esté cerca de 50/50" in text
    # Spanish guardrails keep the numbers.
    assert "7 veces" in text and "1 en 20" in text and "1 en 6" in text
    assert "160%" in text and "50/50" in text and "chi-cuadrado" in text
    assert "Riesgos restantes" in text
    assert "- Detenerse temprano cuando se ve bien" in text
    assert "- Algunas personas nunca reciben el cambio" in text
    # No English report wording or verdicts leak into the Spanish report.
    for english in (
        "Works", "Never breaks", "Breaks at the smallest", "Breaks past",
        "Breaks with short turns", "Doesn't apply", "Can't run",
        "Our recommendation", "Crash test", "Guardrails", "Remaining risks",
        "Check before trusting results", "Do:",
    ):
        assert english not in text, english
    _assert_no_raw_design_ids(text)


def test_spanish_report_renders_not_applicable_and_cant_run_rows():
    table = pd.DataFrame([
        {
            "design": "geo", "problem": "none", "verdict": "works", "breaks_at": None,
            "icon": "✅", "headline": "Works",
            "detail": "catches a real effect of your size 90 times out of 100", "fix": "",
        },
        {
            "design": "geo", "problem": "spillover", "verdict": "cant_run",
            "breaks_at": None, "icon": "❌", "headline": "Can't run with your setup",
            "detail": "geo needs at least 4 regions or groups (2 per side)", "fix": "",
        },
        {
            "design": "geo", "problem": "carryover", "verdict": "not_applicable",
            "breaks_at": None, "icon": "➖", "headline": "Doesn't apply",
            "detail": (
                "everyone stays in the same group for the whole test, so a lingering "
                "effect cannot cross between groups"
            ),
            "fix": "",
        },
    ])
    context = {
        "business_type": "retail", "change": "new layout", "metric": "sales",
        "metric_unit": "", "baseline": 100, "baseline_period": "month",
        "minimum_effect_pct": 2, "duration_days": 28, "n_users": 1000,
        "n_groups": 4, "group_label": "", "interference": [],
    }
    rec = {"design": "geo", "title": "Split whole regions", "why": "w", "do": [], "check": ""}
    text = plain_report_markdown(context, rec, table, [], ["geo"], lang="es")
    assert "No se puede ejecutar con tu configuración — se necesitan al menos 4 regiones" in text
    assert "(2 por lado)" in text
    assert "➖ No se aplica — todos permanecen en el mismo grupo durante toda la prueba" in text
    assert "Dividir regiones enteras" in text
    assert "geo" not in text
    assert "no se indicó nada" in text  # no interference values
    assert "No se marcaron riesgos adicionales." in text


def test_spanish_report_renders_low_risk_not_applicable_row():
    table = pd.DataFrame([
        {
            "design": "user_level", "problem": "none", "verdict": "works",
            "breaks_at": None, "icon": "✅", "headline": "Works",
            "detail": "catches a real effect of your size 90 times out of 100",
            "fix": "",
        },
        {
            "design": "user_level", "problem": "spillover", "verdict": "not_applicable",
            "breaks_at": None, "icon": "➖", "headline": "Likely low risk for you",
            "detail": (
                "this problem doesn't seem to apply to your setup — but it can "
                "still happen, so keep it in mind"
            ),
            "fix": "",
        },
    ])
    context = {
        "business_type": "retail", "change": "new layout", "metric": "sales",
        "metric_unit": "", "baseline": 100, "baseline_period": "month",
        "minimum_effect_pct": 2, "duration_days": 28, "n_users": 1000,
        "n_groups": 0, "group_label": "", "interference": [],
    }
    rec = {"design": "user_level", "title": "Split people", "why": "w", "do": [], "check": ""}
    text = plain_report_markdown(context, rec, table, [], ["user_level"], lang="es")
    assert "Probablemente sea un riesgo bajo para ti" in text
    assert "tenlo en cuenta" in text
    assert "low risk" not in text


def test_spanish_report_translates_low_and_none_srm_and_fallback_peeking():
    context, rec, table, _, designs = _inputs()
    # SRM guardrail messages as produced once the card follows the risk rating.
    none_item = {
        "problem": "srm", "title": "Some people never get the change",
        "message": (
            "Sample ratio mismatch isn't expected to be a problem here — everyone "
            "gets the update. It is still worth checking that the split is close to "
            "50/50 (a chi-square test) before trusting results."
        ),
        "fixes": [
            "check that the split is close to 50/50 (a chi-square test) before "
            "trusting results"
        ],
    }
    low_item = {
        "problem": "srm", "title": "Some people never get the change",
        "message": (
            "Sample ratio mismatch is unlikely here. Still check that the split is "
            "close to 50/50 (a chi-square test) before trusting results."
        ),
        "fixes": [
            "check that the split is close to 50/50 (a chi-square test) before "
            "trusting results"
        ],
    }
    high_item = {
        "problem": "srm", "title": "Some people never get the change",
        "message": (
            "Sample ratio mismatch isn't in the grid because it breaks every design "
            "the same way. For your setup: old app versions. If even 5% of your "
            "least-active treated users silently drop out (for example, the new "
            "version crashes on old phones), the treated group looks better than it "
            "is: the estimate is biased upward by about 160% and every design here "
            "would call it a win. Check that the split is close to 50/50 (a "
            "chi-square test) before trusting any result."
        ),
        "fixes": [
            "check that the split is close to 50/50 (a chi-square test) before "
            "trusting results"
        ],
    }
    text = plain_report_markdown(
        context, rec, table, [none_item], designs, best_block_days=7, lang="es"
    )
    assert "no se espera que sea un problema aquí" in text
    assert "everyone gets the update" not in text  # English why is dropped
    assert "160%" not in text
    assert "chi-cuadrado" in text

    text = plain_report_markdown(
        context, rec, table, [low_item], designs, best_block_days=7, lang="es"
    )
    assert "es poco probable aquí" in text
    assert "160%" not in text
    assert "chi-cuadrado" in text

    text = plain_report_markdown(
        context, rec, table, [high_item], designs, best_block_days=7, lang="es"
    )
    assert "old app versions" not in text  # English why is dropped
    assert "Para tu configuración" not in text
    assert "160%" in text and "5%" in text and "50/50" in text
    assert "chi-cuadrado" in text
    assert "For your setup" not in text

    # A peeking guardrail without the expected numbers still gets Spanish copy.
    odd = [{
        "problem": "peeking", "title": "Checking results early",
        "message": "Something unexpected.", "fixes": [],
    }]
    text = plain_report_markdown(
        context, rec, table, odd, designs, best_block_days=7, lang="es"
    )
    assert "Detenerse temprano cuando se ve bien" in text
    assert "Something unexpected" not in text


def test_spanish_report_formats_large_counts_and_keeps_unknown_group_words():
    context, rec, table, guards, designs = _inputs()
    context = {**context, "n_users": 50000, "n_groups": 1200, "group_label": "pod"}
    text = plain_report_markdown(
        context, rec, table, guards, designs, best_block_days=7, lang="es"
    )
    assert "- Personas en la prueba: 50.000" in text
    assert "- Grupos: 1.200 pod" in text
    assert "Alternar por pod" in text
    # Small numbers and other fields are left as-is.
    assert "- Duración: 21 días" in text
    assert "- Línea base: 2.1 por semana" in text


def test_report_rejects_unknown_language():
    context, rec, table, guards, designs = _inputs()
    with pytest.raises(ValueError):
        plain_report_markdown(context, rec, table, guards, designs, lang="fr")
    # Language aliases are accepted.
    assert plain_report_markdown(
        context, rec, table, guards, designs, lang="Español"
    ).startswith("# Informe")


def test_spanish_fix_for_a_group_randomized_underpowered_design():
    # #18: geo's "too small" fix is about groups and the change size, in Spanish.
    from experiment_flight_sim.report import _fix_es

    assert _fix_es(
        "none", "underpowered", "add more cities or test a bigger change", None, "city"
    ) == "sumar más ciudades o probar un cambio más grande"
    assert _fix_es(
        "none", "underpowered", "add more groups or test a bigger change", None, ""
    ) == "sumar más grupos o probar un cambio más grande"
    assert _fix_es(
        "spillover", "breaks_at_smallest", "split whole cities (geo)", None, "city"
    ) == "dividir ciudades enteras"


# --------------------------------------------------------- settings formatting
def test_format_setting_whole_numbers_and_decimals():
    from experiment_flight_sim.labels import format_setting

    for value, expected in [
        (28, "28"),
        (28.0, "28"),
        ("28.0", "28"),
        (50000.0, "50000"),
        ("50000", "50000"),
        (0.3, "0.3"),
        ("0.30", "0.3"),
        (0.05, "0.05"),
        (0.5, "0.5"),
        (3.25, "3.25"),
        ("not simulated", "not simulated"),
        (None, ""),
    ]:
        assert format_setting(value) == expected, value


def test_report_settings_lines_show_whole_numbers_as_integers():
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
    _, _, table, guards, designs = _inputs()
    for lang in ("en", "es"):
        text = plain_report_markdown(
            context, rec, table, guards, designs,
            best_block_days=7, lang=lang,
        )
        assert "28.0" not in text
        assert "50000.0" not in text
        assert "20.0" not in text
        assert "3.0%" not in text
