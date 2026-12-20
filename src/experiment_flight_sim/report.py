"""Plain-language experiment report, in English and Spanish.

Turns the same plain inputs the results page already has (intake context,
recommendation, crash-test summary and guardrails) into a shareable Markdown
report. No model calls: everything here is deterministic.

The English report keeps the app's current plain-language wording. The
Spanish report is rendered from the crash table's verdicts and numbers with
Spanish templates (the English detail/fix strings are parsed for their
numbers, never copied into the Spanish text), so the Spanish report contains
no English prose and no internal design IDs. The free-text recommendation
prose ("why", "do", "check") is model-written English, so the Spanish
recommendation is generated deterministically from the crash table and
guardrails instead of leaving English sentences in the Spanish report.
"""

from __future__ import annotations

import math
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

PROBLEM_ORDER: tuple[str, ...] = ("none", "spillover", "carryover")

# --------------------------------------------------------------- Spanish copy
_DESIGN_TITLES_ES: dict[str, str] = {
    "user_level": "Dividir a las personas",
    "switchback": "Alternar por región",
    "geo": "Dividir regiones enteras",
    "cuped": "Dividir personas + usar comportamiento pasado",
}

_DESIGN_SMALL_PRINT_ES: dict[str, str] = {
    "user_level": "prueba A/B estándar",
    "switchback": "switchback, turnos de varios días",
    "geo": "prueba por grupos (clústeres)",
    "cuped": "CUPED, se necesitan menos personas",
}

_PROBLEM_TITLES_ES: dict[str, str] = {
    "none": "Si todo sale según el plan",
    "spillover": "Las personas se influyen entre sí",
    "carryover": "El efecto sigue presente después del cambio",
    "peeking": "Detenerse temprano cuando se ve bien",
    "srm": "Algunas personas nunca reciben el cambio",
    "novelty": "El efecto se desgasta con el tiempo",
}

_INTERFERENCE_EN: dict[str, str] = {
    "shared_supply": "people share couriers, inventory or capacity",
    "social_ties": "friends and peers affect each other",
    "shared_account": "people share team accounts",
    "shared_location": "people in the same place affect each other",
    "none": "nothing is shared",
}

_INTERFERENCE_ES: dict[str, str] = {
    "shared_supply": "comparten repartidores, inventario o capacidad",
    "social_ties": "amistades y conocidos se afectan entre sí",
    "shared_account": "comparten cuentas de equipo",
    "shared_location": "personas en el mismo lugar se afectan entre sí",
    "none": "no se comparte nada",
}

_GROUP_WORDS_ES: dict[str, tuple[str, str]] = {
    # English group word -> (singular, plural) in Spanish.
    "city": ("ciudad", "ciudades"),
    "cities": ("ciudad", "ciudades"),
    "region": ("región", "regiones"),
    "regions": ("región", "regiones"),
    "store": ("tienda", "tiendas"),
    "stores": ("tienda", "tiendas"),
    "company": ("empresa", "empresas"),
    "companies": ("empresa", "empresas"),
    "account": ("cuenta", "cuentas"),
    "accounts": ("cuenta", "cuentas"),
    "team": ("equipo", "equipos"),
    "teams": ("equipo", "equipos"),
    "restaurant": ("restaurante", "restaurantes"),
    "restaurants": ("restaurante", "restaurantes"),
    "neighborhood": ("barrio", "barrios"),
    "neighborhoods": ("barrio", "barrios"),
    "zone": ("zona", "zonas"),
    "zones": ("zona", "zonas"),
    "school": ("escuela", "escuelas"),
    "schools": ("escuela", "escuelas"),
    "group": ("grupo", "grupos"),
    "groups": ("grupo", "grupos"),
    "warehouse": ("almacén", "almacenes"),
    "warehouses": ("almacén", "almacenes"),
    "market": ("mercado", "mercados"),
    "markets": ("mercado", "mercados"),
    "country": ("país", "países"),
    "countries": ("país", "países"),
    "state": ("estado", "estados"),
    "states": ("estado", "estados"),
    "office": ("oficina", "oficinas"),
    "offices": ("oficina", "oficinas"),
    "branch": ("sucursal", "sucursales"),
    "branches": ("sucursal", "sucursales"),
    "clinic": ("clínica", "clínicas"),
    "clinics": ("clínica", "clínicas"),
}

_PERIOD_ES: dict[str, str] = {
    "day": "día",
    "days": "días",
    "week": "semana",
    "weeks": "semanas",
    "month": "mes",
    "months": "meses",
    "year": "año",
    "years": "años",
}

_PEEKING_TITLE_ES = "Detenerse temprano cuando se ve bien"
_SRM_TITLE_ES = "Algunas personas nunca reciben el cambio"


def _text(value: object) -> str:
    """Clean string from a possibly missing/NaN cell."""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def _finite(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _normalize_lang(lang: str) -> str:
    code = str(lang or "en").strip().lower()
    if code in ("en", "english"):
        return "en"
    if code in ("es", "español", "espanol", "spanish"):
        return "es"
    raise ValueError(f"unsupported report language: {lang!r} (use 'en' or 'es')")


# --------------------------------------------------------------- design names
def _group_word_es(group_label: str, plural: bool = False) -> str:
    """Spanish word for a group label; common English words are translated.

    Unknown words are kept as given.
    """
    groups = group_label.strip()
    if not groups:
        return ""
    pair = _GROUP_WORDS_ES.get(groups.lower())
    if pair is None:
        return groups
    return pair[1] if plural else pair[0]


def _count_es(value: object) -> str:
    """Large counts with Spanish thousands separators ('50.000'), else as given."""
    text = _text(value)
    if not text:
        return text
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return text
    if not math.isfinite(number) or number != int(number) or abs(number) < 1000:
        return text
    return f"{int(number):,}".replace(",", ".")


def _design_title_es(design: str, group_label: str = "") -> str:
    if design == "switchback" and group_label.strip():
        return f"Alternar por {_group_word_es(group_label)}"
    if design == "geo" and group_label.strip():
        return f"Dividir {_group_word_es(group_label, plural=True)} enteras"
    return _DESIGN_TITLES_ES.get(design, design)


def _design_small_print_es(design: str, block_days: int | None = None) -> str:
    if design == "switchback":
        if block_days:
            return f"switchback, turnos de {int(block_days)} días"
        return _DESIGN_SMALL_PRINT_ES["switchback"]
    return _DESIGN_SMALL_PRINT_ES.get(design, design)


def _risk_name_en(failure: str) -> str:
    if failure in PROBLEM_TITLES:
        return PROBLEM_TITLES[failure]
    if failure == "novelty":
        return "Novelty wears off"
    return failure.replace("_", " ").capitalize()


def _risk_name_es(failure: str) -> str:
    return _PROBLEM_TITLES_ES.get(failure, failure.replace("_", " ").capitalize())


def _interference_text(values: object, lang: str) -> str:
    items = [str(v) for v in (values or []) if str(v).strip()]
    if not items:
        return "no se indicó nada" if lang == "es" else "nothing was noted"
    mapping = _INTERFERENCE_ES if lang == "es" else _INTERFERENCE_EN
    fallback = (
        "las personas pueden afectarse entre sí"
        if lang == "es"
        else "people can affect each other"
    )
    return "; ".join(mapping.get(item, fallback) for item in items)


def _period_es(period: object) -> str:
    text = _text(period)
    return _PERIOD_ES.get(text.lower(), text)


# ------------------------------------------------------------ Spanish templates
def _translate_note_es(note: str) -> str:
    """Spanish rendering of a crash-table 'can't run' note (never a raw ID)."""
    text = note.strip()
    if not text or text == "this design can't run with your setup":
        return "esta configuración no se puede ejecutar con este diseño"
    if text == "this design can't be tested for this problem yet":
        return "este problema todavía no se puede probar con este diseño"
    match = re.search(
        r"needs at least (\d+) regions or groups(?: \((\d+) per side\))?", text
    )
    if match:
        base = f"se necesitan al menos {match.group(1)} regiones o grupos"
        if match.group(2):
            return f"{base} ({match.group(2)} por lado)"
        return base
    match = re.search(r"needs at least (\d+) time blocks", text)
    if match:
        return f"se necesitan al menos {match.group(1)} bloques de tiempo"
    match = re.search(r"needs at least (\d+) days", text)
    if match:
        return f"se necesitan al menos {match.group(1)} días"
    return "este diseño no se puede ejecutar con tu configuración"


def _fix_es(
    problem: str,
    verdict: str,
    fix: str,
    best_block_days: int | None,
    group_label: str = "",
) -> str:
    """Spanish rendering of a crash-table fix, derived from its known templates."""
    text = fix.strip()
    if not text:
        return ""
    singular = _group_word_es(group_label) or "región"
    plural = _group_word_es(group_label, plural=True) or "regiones"
    takes_turns = "take turns by" in text
    splits_whole = "split whole" in text
    if takes_turns or splits_whole:
        options = []
        if takes_turns:
            options.append(f"alternar por {singular}")
        if splits_whole:
            options.append(f"dividir {plural} enteras")
        return " o ".join(options)
    if "test a bigger change" in text:
        groups = _group_word_es(group_label, plural=True) or "grupos"
        return f"sumar más {groups} o probar un cambio más grande"
    if "raise the smallest effect" in text:
        return (
            "aumentar el efecto más pequeño que vale la pena detectar, sumar más "
            "personas o usar el comportamiento pasado (CUPED)"
        )
    match = re.search(r"switch every (\d+) days", text)
    if match:
        suffix = " (todavía no simulado)" if "(not simulated yet)" in text else ""
        return (
            f"cambia cada {match.group(1)} días y salta el primer día de cada turno"
            f"{suffix}"
        )
    if "switch less often" in text:
        return (
            "cambia con menos frecuencia (turnos más largos) y salta el primer "
            "día de cada turno"
        )
    if problem == "carryover" and verdict in ("breaks_at_smallest", "breaks_past"):
        return (
            "cambia con menos frecuencia (turnos más largos) y salta el primer "
            "día de cada turno"
        )
    return "sigue las indicaciones de este problema"


def _headline_detail_es(
    problem: str, verdict: str, detail: str, breaks_at: object
) -> tuple[str, str]:
    """Spanish (headline, detail) for one crash-table row, from its numbers."""
    if verdict == "works":
        if problem == "none":
            match = re.search(r"(\d+) times out of 100", detail)
            if match:
                return (
                    "Funciona",
                    "detecta un efecto real de tu tamaño "
                    f"{match.group(1)} veces de cada 100",
                )
            return "Funciona", "detecta efectos reales de tu tamaño"
        match = re.search(r"switch every (\d+) days", detail)
        if match:
            return (
                f"Funciona con turnos de {match.group(1)} días",
                f"cambia cada {match.group(1)} días; los turnos más cortos dan "
                "una respuesta engañosa",
            )
        return "Funciona", "se mantiene confiable con los ajustes indicados"
    if verdict == "underpowered":
        return (
            "Demasiado pequeño para detectarlo",
            "demasiado pequeño para detectarlo con confianza",
        )
    if verdict == "never_breaks":
        match = re.search(r"up to (\d+)%", detail)
        if match and "leaking" in detail:
            return (
                "Nunca falla",
                "se mantiene confiable con cualquier cantidad de filtración que "
                f"probamos (hasta {match.group(1)}%)",
            )
        if match and "lingering" in detail:
            return (
                "Nunca falla",
                "se mantiene confiable con cualquier cantidad de efecto persistente "
                f"que probamos (hasta {match.group(1)}%)",
            )
        return "Nunca falla", "se mantiene confiable en todo lo que probamos"
    if verdict == "breaks_at_smallest":
        match = re.search(r"shorter turns than (\d+) days", detail)
        if match:
            return (
                "Falla con turnos cortos",
                f"turnos más cortos que {match.group(1)} días dan una respuesta engañosa",
            )
        match = re.search(r"even (\d+)%", detail)
        amount = match.group(1) if match else None
        if amount and "leaking" in detail:
            return (
                "Falla desde la cantidad más pequeña",
                f"incluso {amount}% de filtración lo vuelve engañoso",
            )
        if amount and "lingering" in detail:
            return (
                "Falla desde la cantidad más pequeña",
                f"incluso {amount}% del efecto persistente da una respuesta engañosa",
            )
        return (
            "Falla desde la cantidad más pequeña",
            "incluso la cantidad más pequeña lo vuelve engañoso",
        )
    if verdict == "breaks_past":
        number = _finite(breaks_at)
        pct = round(number * 100) if number is not None else None
        if pct is None:
            match = re.search(r"(\d+)%", detail)
            pct = int(match.group(1)) if match else None
        shown = f"{pct}%" if pct is not None else "cierta cantidad"
        if "lingering" in detail:
            return (
                f"Falla a partir de {shown}",
                f"{shown} del efecto persistente o más da una respuesta engañosa",
            )
        if "leaking" in detail:
            return (
                f"Falla a partir de {shown}",
                f"{shown} de filtración o más lo vuelve engañoso",
            )
        return f"Falla a partir de {shown}", f"a partir de {shown} da una respuesta engañosa"
    if verdict == "needs_turns":
        days = re.search(r"(\d+)-day turns", detail)
        pct = re.search(r"about (\d+)% of the real effect", detail)
        if days and pct:
            return (
                f"Necesita turnos de {days.group(1)} días",
                f"incluso con turnos de {days.group(1)} días muestra alrededor del "
                f"{pct.group(1)}% del efecto real",
            )
        return "Necesita turnos más largos", "con turnos cortos da una respuesta engañosa"
    if verdict == "cant_run":
        return "No se puede ejecutar con tu configuración", _translate_note_es(detail)
    if verdict == "not_applicable":
        if "same group" in detail:
            return (
                "No se aplica",
                "todos permanecen en el mismo grupo durante toda la prueba, así "
                "que un efecto persistente no puede pasar de un grupo a otro",
            )
        if "keep it in mind" in detail:
            return (
                "Probablemente sea un riesgo bajo para ti",
                "este problema no parece aplicarse a tu configuración, pero "
                "puede ocurrir igualmente; tenlo en cuenta",
            )
        return "No se aplica", "este problema no aplica a este diseño"
    return "Resultado", ""


def _peeking_message_es(message: str) -> str:
    times = re.search(r"(\d+) times over (\d+) days", message)
    odds = re.search(r"1 in 20 to about 1 in (\d+)", message)
    if times and odds:
        return (
            f"Revisar los resultados {times.group(1)} veces en {times.group(2)} días "
            "y detenerse con el primer resultado que se vea bien aumenta la "
            "probabilidad de una victoria falsa de 1 en 20 a aproximadamente "
            f"1 en {odds.group(1)}."
        )
    if times:
        return (
            f"Revisar los resultados {times.group(1)} veces en {times.group(2)} días "
            "y detenerse con el primer resultado que se vea bien aumenta la "
            "probabilidad de una victoria falsa muy por encima de 1 en 20."
        )
    return (
        "Revisar los resultados durante la prueba y detenerse con el primer "
        "resultado que se vea bien aumenta mucho la probabilidad de una victoria "
        "falsa (debería ser 1 en 20)."
    )


def _peeking_fix_es(fix: str) -> str:
    text = fix.strip()
    if "end date" in text:
        return (
            "elige la fecha de fin ahora y no te detengas con el primer resultado "
            "que se vea bien"
        )
    if "sequential test" in text or "O'Brien-Fleming" in text:
        return (
            "si quieres detenerte antes, usa una prueba secuencial, por ejemplo "
            "O'Brien-Fleming"
        )
    return text


def _srm_message_es(message: str) -> str:
    text = message.strip()
    # The intake's "why" phrase is model-written English, so it is never
    # embedded in the Spanish message; only the numbers and the split check stay.
    if "isn't expected to be a problem here" in text:
        return (
            "El desajuste en la proporción de la muestra no se espera que sea un "
            "problema aquí. Aun así vale la pena revisar que la división esté "
            "cerca de 50/50 (una prueba de chi-cuadrado) antes de confiar en los "
            "resultados."
        )
    if "unlikely here" in text:
        return (
            "El desajuste en la proporción de la muestra es poco probable aquí. "
            "Aun así, revisa que la división esté cerca de 50/50 (una prueba de "
            "chi-cuadrado) antes de confiar en los resultados."
        )
    loss = re.search(r"If even (\d+)%", text)
    loss_pct = loss.group(1) if loss else "5"
    return (
        "El desajuste en la proporción de la muestra no está en la cuadrícula "
        "porque afecta a todos los diseños por igual. "
        f"Si aunque sea {loss_pct}% de tus usuarios tratados menos "
        "activos desaparecen sin aviso (por ejemplo, la nueva versión falla en "
        "teléfonos viejos), el grupo tratado se ve mejor de lo que es: la "
        "estimación está sesgada hacia arriba alrededor de un 160% y todos los "
        "diseños de aquí lo llamarían una victoria. Revisa que la división esté "
        "cerca de 50/50 (una prueba de chi-cuadrado) antes de confiar en "
        "cualquier resultado."
    )


def _srm_fix_es(fix: str) -> str:
    text = fix.strip()
    if "50/50" in text or "chi-square" in text:
        return (
            "revisa que la división esté cerca de 50/50 (una prueba de "
            "chi-cuadrado) antes de confiar en los resultados"
        )
    return text


def _guardrail_es(item: Mapping[str, Any]) -> tuple[str, str, list[str]]:
    problem = _text(item.get("problem"))
    fixes = [_text(f) for f in (item.get("fixes") or []) if _text(f)]
    if problem == "peeking":
        return (
            _PEEKING_TITLE_ES,
            _peeking_message_es(_text(item.get("message"))),
            [_peeking_fix_es(f) for f in fixes],
        )
    if problem == "srm":
        return (
            _SRM_TITLE_ES,
            _srm_message_es(_text(item.get("message"))),
            [_srm_fix_es(f) for f in fixes],
        )
    return _text(item.get("title")), _text(item.get("message")), fixes


# ------------------------------------------------------------------- sections
def _experiment_lines(context: Mapping[str, Any], designs: Sequence[str],
                      best_block_days: int | None, lang: str) -> list[str]:
    group_label = _text(context.get("group_label"))
    if lang == "es":
        lines = [
            "## Experimento",
            f"- Negocio: {_text(context.get('business_type'))}",
            f"- Cambio: {_text(context.get('change'))}",
        ]
        metric = _text(context.get("metric"))
        unit = _text(context.get("metric_unit"))
        lines.append(f"- Métrica: {metric}" + (f" ({unit})" if unit else ""))
        baseline = format_setting(context.get("baseline"))
        period = _period_es(context.get("baseline_period"))
        lines.append(f"- Línea base: {baseline} por {period}".rstrip())
        lines.append(
            "- Aumento más pequeño que vale la pena detectar: "
            f"{format_setting(context.get('minimum_effect_pct'))}%"
        )
        days = format_setting(context.get("duration_days"))
        lines.append(f"- Duración: {days} días" if days else "- Duración: no indicada")
        lines.append(
            f"- Personas en la prueba: "
            f"{_count_es(format_setting(context.get('n_users')))}"
        )
        groups = _count_es(format_setting(context.get("n_groups")))
        group_word = _group_word_es(group_label, plural=True)
        lines.append(f"- Grupos: {groups} {group_word}".rstrip())
        lines.append(
            "- Qué se comparte: "
            + _interference_text(context.get("interference"), lang)
        )
        lines.append(
            "- Diseños comparados: "
            + ", ".join(
                f"{_design_title_es(d, group_label)} "
                f"({_design_small_print_es(d, best_block_days if d == 'switchback' else None)})"
                for d in designs
            )
        )
        return lines
    lines = [
        "## Experiment",
        f"- Business: {_text(context.get('business_type'))}",
        f"- Change: {_text(context.get('change'))}",
    ]
    metric = _text(context.get("metric"))
    unit = _text(context.get("metric_unit"))
    lines.append(f"- Metric: {metric}" + (f" ({unit})" if unit else ""))
    baseline = format_setting(context.get("baseline"))
    period = _text(context.get("baseline_period"))
    lines.append(f"- Baseline: {baseline} per {period}".rstrip())
    lines.append(
        "- Smallest lift worth detecting: "
        f"{format_setting(context.get('minimum_effect_pct'))}%"
    )
    days = format_setting(context.get("duration_days"))
    lines.append(f"- Duration: {days} days" if days else "- Duration: not given")
    lines.append(
        f"- People in the test: {format_setting(context.get('n_users'))}"
    )
    groups = format_setting(context.get("n_groups"))
    lines.append(f"- Groups: {groups} {group_label}".rstrip())
    lines.append(
        "- What is shared: " + _interference_text(context.get("interference"), lang)
    )
    lines.append(
        "- Designs compared: "
        + ", ".join(
            f"{design_title(d, group_label)} "
            f"({design_small_print(d, best_block_days if d == 'switchback' else None)})"
            for d in designs
        )
    )
    return lines


def _recommendation_lines_en(
    context: Mapping[str, Any],
    rec: Mapping[str, Any],
    best_block_days: int | None,
) -> list[str]:
    group_label = _text(context.get("group_label"))
    design = _text(rec.get("design"))
    title = _text(rec.get("title")) or design_title(design, group_label)
    small = design_small_print(design, best_block_days if design == "switchback" else None)
    lines = ["## Our recommendation", f"**{title}** ({small})"]
    why = _text(rec.get("why"))
    if why:
        lines.append(why)
    for item in rec.get("do") or []:
        text = _text(item)
        if text:
            lines.append(f"- **Do:** {text}")
    check = _text(rec.get("check"))
    if check:
        lines.append(f"- **Check before trusting results:** {check}")
    return lines


def _recommendation_lines_es(
    context: Mapping[str, Any],
    rec: Mapping[str, Any],
    crash_table: pd.DataFrame,
    guardrails: Sequence[Mapping[str, Any]],
    best_block_days: int | None,
) -> list[str]:
    group_word = _group_word_es(_text(context.get("group_label")), plural=True)
    design = _text(rec.get("design"))
    title = _design_title_es(design, _text(context.get("group_label")))
    small = _design_small_print_es(
        design, best_block_days if design == "switchback" else None
    )
    rows = _rows_for_design(crash_table, design)
    positives: list[str] = []
    warnings: list[str] = []
    none_row = rows.get("none")
    if none_row is not None:
        verdict = _text(none_row.get("verdict"))
        if verdict == "works":
            match = re.search(r"(\d+) times out of 100", _text(none_row.get("detail")))
            if match:
                positives.append(
                    f"detecta un efecto real de tu tamaño {match.group(1)} veces de cada 100"
                )
            else:
                positives.append("detecta efectos reales de tu tamaño")
        elif verdict == "underpowered":
            warnings.append(
                "es demasiado pequeño para detectar efectos de tu tamaño con confianza"
            )
        elif verdict == "cant_run":
            warnings.append("no se puede ejecutar con tu configuración")
    problem_clauses = {
        "spillover": "las personas se influyen entre sí",
        "carryover": "el efecto sigue presente después del cambio",
    }
    for problem in ("spillover", "carryover"):
        row = rows.get(problem)
        if row is None:
            continue
        verdict = _text(row.get("verdict"))
        if verdict == "not_applicable":
            continue
        clause = problem_clauses[problem]
        if verdict in ("works", "never_breaks"):
            positives.append(f"se mantiene confiable cuando {clause}")
        elif verdict in ("breaks_at_smallest", "breaks_past", "needs_turns"):
            warnings.append(f"puede fallar cuando {clause}")
        elif verdict == "cant_run":
            warnings.append(f"no se pudo probar cuando {clause}")
    if positives:
        why = f"Elegimos {title} porque " + " y ".join(positives) + "."
    else:
        why = (
            f"Elegimos {title} porque es la opción que mejor se sostiene en las "
            "pruebas simuladas."
        )
    if warnings:
        why += " Ojo: " + "; ".join(warnings) + "."

    do: list[str] = []
    for problem in ("spillover", "carryover"):
        row = rows.get(problem)
        if row is None:
            continue
        fix = _fix_es(
            problem,
            _text(row.get("verdict")),
            _text(row.get("fix")),
            best_block_days,
            _text(context.get("group_label")),
        )
        if fix and fix not in do:
            do.append(fix)
    peeking = next(
        (g for g in guardrails if _text(g.get("problem")) == "peeking"), None
    )
    if peeking:
        for raw_fix in peeking.get("fixes") or []:
            fix = _peeking_fix_es(_text(raw_fix))
            if fix and fix not in do:
                do.append(fix)
                break
    if not do:
        do = ["ejecuta la prueba durante todos los días planeados y no te detengas antes"]

    if group_word:
        check = (
            f"revisa que la división de {group_word} esté cerca de 50/50 antes de "
            "leer los resultados"
        )
    else:
        check = "revisa que la división esté cerca de 50/50 antes de leer los resultados"

    lines = ["## Nuestra recomendación", f"**{title}** ({small})", why]
    for item in do:
        lines.append(f"- **Haz esto:** {item}")
    lines.append(f"- **Antes de confiar en los resultados:** {check}")
    return lines


def _rows_for_design(crash_table: pd.DataFrame, design: str) -> dict[str, dict[str, Any]]:
    if crash_table is None or crash_table.empty:
        return {}
    picked = crash_table[crash_table["design"] == design]
    return {_text(r.get("problem")): dict(r) for r in picked.to_dict("records")}


def _plain_fix_en(fix: str) -> str:
    """Drop internal design IDs the crash table puts in parentheses."""
    return (
        fix.replace(" (switchback)", "")
        .replace(" (geo)", "")
        .replace(" (user_level)", "")
        .replace(" (cuped)", "")
    )


def _crash_lines(
    crash_table: pd.DataFrame,
    designs: Sequence[str],
    group_label: str,
    best_block_days: int | None,
    lang: str,
) -> list[str]:
    heading = (
        "## Prueba de fallos: cuánto puede salir mal antes de que cada diseño falle"
        if lang == "es"
        else "## Crash test: how much can go wrong before each design breaks"
    )
    lines = [heading]
    if crash_table is not None and not crash_table.empty:
        ordered = [d for d in designs]
        ordered += [str(d) for d in crash_table["design"].drop_duplicates() if d not in ordered]
    else:
        ordered = list(designs)
    for design in ordered:
        rows = _rows_for_design(crash_table, design)
        if not rows:
            continue
        turn_days = best_block_days if design == "switchback" else None
        if lang == "es":
            lines.append(
                f"### {_design_title_es(design, group_label)} "
                f"({_design_small_print_es(design, turn_days)})"
            )
        else:
            lines.append(
                f"### {design_title(design, group_label)} "
                f"({design_small_print(design, turn_days)})"
            )
        for problem in PROBLEM_ORDER:
            row = rows.get(problem)
            if row is None:
                continue
            icon = _text(row.get("icon"))
            headline = _text(row.get("headline"))
            detail = _text(row.get("detail"))
            fix = _text(row.get("fix"))
            if lang == "es":
                problem_title = _PROBLEM_TITLES_ES.get(problem, problem)
                headline_es, detail_es = _headline_detail_es(
                    problem, _text(row.get("verdict")), detail, row.get("breaks_at")
                )
                fix_es = _fix_es(
                    problem, _text(row.get("verdict")), fix, best_block_days, group_label
                )
                body = f"{icon} {headline_es}".strip()
                if detail_es:
                    body += f" — {detail_es}"
                lines.append(f"- **{problem_title}:** {body}")
                if fix_es:
                    lines.append(f"  - Solución: {fix_es}")
            else:
                problem_title = PROBLEM_TITLES.get(problem, problem)
                body = f"{icon} {headline}".strip()
                if detail:
                    body += f" — {detail}"
                lines.append(f"- **{problem_title}:** {body}")
                plain_fix = _plain_fix_en(fix)
                if plain_fix:
                    lines.append(f"  - Fix: {plain_fix}")
        lines.append("")
    return lines


def _guardrail_lines(
    guardrails: Sequence[Mapping[str, Any]], lang: str
) -> list[str]:
    lines = ["## Advertencias" if lang == "es" else "## Guardrails", ""]
    for item in guardrails or []:
        if lang == "es":
            title, message, fixes = _guardrail_es(item)
            icon = "⚠️" if _text(item.get("problem")) == "peeking" else "❌"
        else:
            title = _text(item.get("title"))
            message = _text(item.get("message"))
            fixes = [_text(f) for f in (item.get("fixes") or []) if _text(f)]
            icon = "⚠️" if _text(item.get("problem")) == "peeking" else "❌"
        lines.append(f"### {icon} {title}".rstrip())
        if message:
            lines.append(message)
        for fix in fixes:
            lines.append(f"- {fix}")
        lines.append("")
    return lines


def _remaining_risk_lines(
    rec: Mapping[str, Any], lang: str
) -> list[str]:
    failures = [_text(f) for f in (rec.get("remaining_risks") or []) if _text(f)]
    lines = ["## Riesgos restantes" if lang == "es" else "## Remaining risks"]
    if not failures:
        lines.append(
            "- No se marcaron riesgos adicionales."
            if lang == "es"
            else "- None flagged."
        )
        return lines
    mapper = _risk_name_es if lang == "es" else _risk_name_en
    lines += [f"- {mapper(failure)}" for failure in failures]
    return lines


def plain_report_markdown(
    context: Mapping[str, Any] | None,
    recommendation: Mapping[str, Any] | None,
    crash_table: pd.DataFrame,
    guardrails: Sequence[Mapping[str, Any]] | None,
    designs: Sequence[str],
    best_block_days: int | None = None,
    lang: str = "en",
) -> str:
    """Shareable plain-language report of the results, in English or Spanish.

    Parameters are the plain objects the results page already has: the intake
    ``context`` dict, the ``recommendation`` dict (design, title, why, do,
    check, remaining_risks), the ``crash_test_summary`` DataFrame, the
    ``guardrails`` list, the ``designs`` list, the recommended switchback turn
    length, and ``lang`` ("en" or "es").
    """
    code = _normalize_lang(lang)
    context = dict(context or {})
    rec = dict(recommendation or {})
    designs = list(designs or [])
    guardrail_items = list(guardrails or [])
    if code == "es":
        title = "# Informe del experimento en lenguaje sencillo"
        lines = [title, ""]
        lines += _experiment_lines(context, designs, best_block_days, code)
        lines += [""]
        lines += _recommendation_lines_es(
            context, rec, crash_table, guardrail_items, best_block_days
        )
        lines += [""]
        lines += _crash_lines(
            crash_table, designs, _text(context.get("group_label")),
            best_block_days, code,
        )
        lines += _guardrail_lines(guardrail_items, code)
        lines += _remaining_risk_lines(rec, code)
    else:
        title = "# Plain-language experiment report"
        lines = [title, ""]
        lines += _experiment_lines(context, designs, best_block_days, code)
        lines += [""]
        lines += _recommendation_lines_en(context, rec, best_block_days)
        lines += [""]
        lines += _crash_lines(
            crash_table, designs, _text(context.get("group_label")),
            best_block_days, code,
        )
        lines += _guardrail_lines(guardrail_items, code)
        lines += _remaining_risk_lines(rec, code)
    return "\n".join(lines).rstrip() + "\n"
