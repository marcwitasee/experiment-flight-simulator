"""Plain-language names for designs and failure modes (docs/plain-language.md §2).

Shared by the recommendation fallback and the results page so the top of the
page never shows internal design IDs.
"""

from __future__ import annotations

import math


def format_setting(value: object) -> str:
    """Display a setting value: whole numbers as integers, others with decimals.

    ``28.0`` shows as ``28``; ``0.30`` shows as ``0.3``; non-numeric text
    (e.g. ``"not simulated"``) is kept as given.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        if value.is_integer():
            return str(int(value))
        return f"{value:.10g}"
    text = str(value).strip()
    try:
        number = float(text)
    except ValueError:
        return text
    if not math.isfinite(number):
        return text
    if number.is_integer():
        return str(int(number))
    return f"{number:.10g}"


DESIGN_TITLES: dict[str, str] = {
    "user_level": "Split people",
    "switchback": "Take turns by region",
    "geo": "Split whole regions",
    "cuped": "Split people + use past behavior",
}

DESIGN_SMALL_PRINT: dict[str, str] = {
    "user_level": "standard A/B test",
    "switchback": "switchback",
    "geo": "cluster test",
    "cuped": "CUPED, fewer people needed",
}

# Column headings of the crash test (docs/plain-language.md §2, §7).
PROBLEM_TITLES: dict[str, str] = {
    "none": "If everything goes to plan",
    "spillover": "People influence each other",
    "carryover": "Effect lingers after switching",
    "peeking": "Stopping early when it looks good",
    "srm": "Some people never get the change",
}


def _plural(label: str) -> str:
    if label.endswith("y"):
        return label[:-1] + "ies"
    if label.endswith("s"):
        return label
    return label + "s"


def _groups(group_label: str) -> str:
    """The user's word for their groups, plural ('cities'), or '' when unknown."""
    groups = group_label.strip().lower()
    if not groups or groups in ("group", "groups", "region", "regions"):
        return ""
    return _plural(groups)


def groups_word(group_label: str = "") -> str:
    """The user's word for their groups, plural ('cities'), or '' when unknown."""
    return _groups(group_label)


def design_title(design: str, group_label: str = "") -> str:
    """Headline name for a design, using the user's word for groups when known.

    'Take turns by city' (singular, as in the mockup) but 'Split whole cities'.
    """
    groups = _groups(group_label)
    if design == "switchback":
        if not groups:
            return "Take turns by region"
        single = groups[:-3] + "y" if groups.endswith("ies") else groups
        return f"Take turns by {single}"
    if design == "geo":
        return f"Split whole {groups}" if groups else "Split whole regions"
    return DESIGN_TITLES.get(design, design)


def design_small_print(design: str, block_days: int | None = None) -> str:
    """Small print under a design name, e.g. 'switchback, 7-day turns'."""
    if design == "switchback":
        if block_days:
            return f"switchback, {int(block_days)}-day turns"
        return "switchback, turns of several days"
    return DESIGN_SMALL_PRINT.get(design, design)

