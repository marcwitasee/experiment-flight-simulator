"""Red team agent: a strong model proposes attacks, fast models write them.

Flow (docs/spec.md, "Red team agent"):

1. A strong model proposes 5-10 ways the chosen design could fail, outside the
   failure modes the Plan/grid already simulated (spillover, peeking, carryover,
   srm, and whatever the results contain).
2. Fast models write each attack as a failure plug-in module, in parallel.
3. Each module goes through the validation gate (``validation.validate_failure``)
   plus a red-team-side check that it actually moves a pass-rule metric at its
   default intensity, inside the isolated runner (``redteam_sandbox``). A
   module that fails either check is sent back to the writer with the failed
   checks/error for a retry, capped by ``max_retries``.
4. Valid attacks run against every real design and are ranked by the damage
   they do (``redteam_score`` placeholder, owned by the stats lead).

Same division of labor as recommend.py / plan.py: the model proposes and writes,
plain code validates. There is no fake fallback: if no model is available or the
propose call fails, the report says "red team unavailable: <reason>" and holds
no attacks. Built-in failure modules are never dressed up as attacks because
they duplicate the grid.

No Streamlit imports here: the app calls ``run_red_team`` from a button hook and
tests/benchmarks call it headlessly. Every model call is logged in ``RoutingLog``
with the served model, seconds and tokens; ``attack_writing_timing`` summarises
the writer calls per served model (observational, not a controlled comparison).
"""

from __future__ import annotations

import json
import math
import re
import time
import zlib
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from typing import Any

import pandas as pd

from experiment_flight_sim.failures import carryover, peeking, spillover, srm
from experiment_flight_sim.intake import JSON_RESPONSE_FORMAT, SIMULATION_DEFAULTS, extract_json
from experiment_flight_sim.labels import design_title
from experiment_flight_sim.recommend import FAILURE_LABELS
from experiment_flight_sim.redteam_score import (
    BROKE,
    COULDN_T_SCORE,
    HELD,
    MEMORY_ERROR_MESSAGE,
    TOO_NOISY,
    is_memory_error,
    score_row,
)
from experiment_flight_sim.summary import high_risk_breaks

# --- Tunables (defaults keep the demo usable on the ~1 GB cloud box) ---------
# Routed reasoning models (e.g. deepseek-v4p1-flash-ultrafast) spend 4,000-8,000
# hidden reasoning tokens before any visible text: a 4,096 cap cut every writer
# call off before the module appeared. These budgets leave room for reasoning
# plus a compact module on the first call; only generated tokens are billed.
PROPOSE_MAX_TOKENS = 8192
WRITE_MAX_TOKENS = 8192
WRITER_THREADS = 3
DEFAULT_N_ATTACKS = 5
DEFAULT_N_RUNS = 100
DEFAULT_MAX_RETRIES = 2
RUN_TIMEOUT_S = 60.0
MAX_IDEAS = 10

PROPOSE_RETRY_NOTE = (
    "Your last reply was not valid JSON. Return ONLY the JSON object with the "
    "'attacks' list — no prose."
)
PROPOSE_EMPTY_RETRY_NOTE = (
    "None of those attacks were usable: they duplicated already-simulated "
    "failure modes or were missing required fields. Propose 5 to 10 NEW "
    "attacks, each with slug, title, mechanism, intensity_key, "
    "default_intensity, brief and how_to_detect filled in. Return ONLY the "
    "JSON object."
)
PROPOSE_DETECT_RETRY_NOTE = (
    "Some attacks are missing how_to_detect. Return the SAME attacks again "
    "with how_to_detect filled in for every one (one plain line on what to "
    "check in the data to spot it): {slugs}. Return ONLY the JSON object."
)
WRITE_RETRY_NOTE = (
    "Your last reply did not contain a complete Python module in a ```python "
    "code block. Return ONLY one ```python code block with the complete module "
    "— no prose."
)
# Cut-off writer retry: when hidden reasoning burns the whole budget, resending
# the long thread often loops again (observed 16k -> 32k cut on the same idea).
# A short fresh prompt with no example resets the model and reliably produces a
# compact module in 2-7k tokens.
MINI_WRITE_PROMPT = """Write a very short Python module (15-25 lines, plain numpy/pandas) for an
experiment simulator.
DataFrame columns: unit_id, cluster_id, day, n_days, n_units, base_rate, rate,
treated (0/1). One row per unit (or per cluster) per time bin; outcomes are
drawn from `rate` after apply returns.
Required: INTENSITY_KEY = "<key>" and def apply(data, spec, rng): change `rate`
and return data.copy(). Optional GRAIN = "cluster".
Rules: strength = float(spec.get(INTENSITY_KEY, <default>)); if strength == 0
return data.copy() unchanged. Keep columns unit_id, cluster_id, day, treated,
rate. Read the lift from treated rows as rate / base_rate - 1 (not
spec["true_effect"]). Only numpy, pandas, math; no file/OS/network access; fast
on 50,000 rows. Return ONLY the ```python code block, no explanation."""


def build_mini_attack_messages(
    idea: AttackIdea,
    spec: Mapping[str, Any],
    recommended_design: str | None,
) -> list[dict[str, str]]:
    """Compact fresh prompt used when a writer reply was cut off."""
    compact_spec = {
        key: spec[key]
        for key in ("days", "block_days", "split", "n_users", "n_regions")
        if key in spec
    }
    content = (
        f"{MINI_WRITE_PROMPT}\n\n"
        f"Design: {recommended_design}\n"
        f"Spec: {json.dumps(compact_spec)}\n"
        f"Idea: {idea.title}. {idea.mechanism}\n"
        f"Brief: {idea.brief}\n"
        f"INTENSITY_KEY = {idea.intensity_key!r}, default intensity = "
        f"{idea.default_intensity}."
    )
    return [{"role": "user", "content": content}]

# Spec keys the attack's INTENSITY_KEY must not shadow.
RESERVED_SPEC_KEYS = frozenset(SIMULATION_DEFAULTS) | {"metric_type", "block_days"}

# Library failure modes and the names/phrases that mean "this duplicates one".
LIBRARY_FAILURE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "spillover": ("spillover",),
    "srm": ("srm", "sample ratio mismatch", "sample-ratio mismatch"),
    "peeking": ("peeking", "peek"),
    "novelty": ("novelty",),
    "carryover": ("carryover", "carry-over", "carry over"),
}
_LIBRARY_INTENSITY_KEYS = frozenset(
    {
        getattr(module, "INTENSITY_KEY", "")
        for module in (spillover, srm, peeking, carryover)
    }
)
_LIBRARY_SLUGS = frozenset(
    {"none", "spillover", "srm", "peeking", "novelty", "carryover"}
    | {"no_failure", "sample_ratio_mismatch", "novelty_decay"}
)

PROPOSE_SYSTEM_PROMPT = """You are the red team of an experiment-design simulator.
A design has been chosen for an experiment. Propose 5 to 10 concrete ways THIS
design could fail in the real world — realistic mechanisms the simulation grid
has NOT already covered.

The failure modes already simulated (do NOT propose these again, and do not
just rename them):
{already_tested}

Examples of the kind of attack wanted: delivery backlogs lasting longer than the
switchback window; a regional outage removing part of the data; treated users
changing behaviour in a way the estimator misreads.

Use only the experiment spec, the recommended design and the designs simulated.
Each attack will be written as a small Python plug-in that corrupts the
simulated data (one DataFrame per run) before estimation. An attack needs a
knob that scales its strength (intensity 0 = no change) so it can be validated.

Return ONLY a JSON object with this key:
- "attacks": list of 5-10 objects, each with:
  - "slug": short snake_case identifier, unique, not a library failure name
  - "title": short human name (a few words)
  - "mechanism": 1-2 plain-English sentences explaining what goes wrong and
    why the design gives a wrong answer; avoid statistical jargon (no "bias",
    "false positive", "coverage", "estimator", "FPR")
  - "intensity_key": snake_case spec key that sets the strength (e.g. "backlog_days")
  - "default_intensity": positive number for a realistic default strength
  - "brief": 1-2 sentences telling the writer what the plug-in should do to the
    data; keep it simple enough to implement in about 30 lines of numpy/pandas
  - "how_to_detect": one plain line saying what to check in the data during
    the test to spot this problem (what to look at and what would look wrong)
  - "procedure_fix": optional; one step that lowers the risk without changing
    the design (for example a washout, a balanced schedule, or a check to run
    during the test) — a process step, not a different design

No markdown, no explanation — JSON only."""

WRITE_SYSTEM_PROMPT = """Write one small Python plug-in for an experiment simulator. Be brief and
direct: write the simplest code that implements the idea (15-40 lines, simple
numpy/pandas, no classes, no long comments, no helper functions unless needed).

Data: a pandas DataFrame with columns unit_id, cluster_id, day, n_days,
n_units, base_rate (expected outcome under control), rate (expected outcome,
lifted on treated rows), treated (0/1). One row per unit (or per cluster) per
time bin. Outcomes are drawn from `rate` after apply returns.

Required:
- INTENSITY_KEY = "<the idea's intensity_key>"
- def apply(data, spec, rng): change `rate` and return data.copy()

Optional: GRAIN = "cluster" (default "unit"); def looks(spec) -> list[int].

Rules:
- strength = float(spec.get(INTENSITY_KEY, <default>)); if strength == 0 return
  data.copy() unchanged (same shape, same rate).
- Keep columns unit_id, cluster_id, day, treated, rate.
- Read the realized lift from the data: on treated rows rate / base_rate - 1
  (not spec["true_effect"]), so null runs (true_effect 0) see no effect.
- Imports: numpy, pandas, math, scipy.stats only. No file, OS, network or
  dynamic-code access (open, exec, eval, getattr, os, sys, read_csv, to_csv).
- Fast: up to 50,000 rows, called many times. Vectorize with numpy.

Example:
```python
{example}
```

Return ONLY the ```python code block, no explanation."""

EXAMPLE_ATTACK = '''import numpy as np
import pandas as pd

INTENSITY_KEY = "late_fatigue"
GRAIN = "cluster"


def apply(data, spec, rng):
    fatigue = float(spec.get(INTENSITY_KEY, 0.2))
    out = data.copy()
    if fatigue == 0.0:
        return out
    treated = out["treated"].to_numpy() == 1
    late = out["day"].to_numpy() >= int(spec["days"]) // 2
    out.loc[treated & late, "rate"] *= 1.0 - fatigue
    return out
'''


@dataclass(frozen=True)
class AttackIdea:
    """One proposed attack, validated against the library failure names.

    ``how_to_detect`` is the one plain line on what to check in the data to
    spot the problem during the test, and ``procedure_fix`` an optional
    process step that lowers the risk without changing the design (#16/#21).
    Both may be empty: a missing detection line never costs a valid attack —
    the card falls back to a note built from ``mechanism``.
    """

    slug: str
    title: str
    mechanism: str
    intensity_key: str
    default_intensity: float
    brief: str
    how_to_detect: str = ""
    procedure_fix: str = ""
    target_design: str = ""


@dataclass
class AttackResult:
    """Outcome for one attack idea: written, gated, scored, or not."""

    idea: AttackIdea
    status: str  # "valid" | "rejected"
    source: str | None = None
    attempts: int = 0
    checks: dict[str, bool] = field(default_factory=dict)
    error: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RedTeamReport:
    """Everything the red team produced, with raw metrics for re-scoring."""

    status: str  # "ok" | "unavailable"
    recommended_design: str | None
    designs: list[str]
    ideas: list[AttackIdea] = field(default_factory=list)
    attacks: list[AttackResult] = field(default_factory=list)
    rejected_ideas: list[dict[str, str]] = field(default_factory=list)
    skipped_designs: list[str] = field(default_factory=list)
    reason: str | None = None
    n_runs: int = 0
    seed: int = 42
    source: str = "model"  # "model" or "unavailable"
    # The grid's no-failure ("none") rows, one per design: each attack is
    # scored against the same design's baseline (see redteam_score.score_row).
    baseline_rows: list[dict[str, Any]] = field(default_factory=list)
    # Wall-clock seconds per stage of the run (invent, write in parallel,
    # check, score, total), filled by ``run_red_team``.
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def available(self) -> bool:
        return self.status == "ok"

    def valid_attacks(self) -> list[AttackResult]:
        return [attack for attack in self.unique_attacks() if attack.status == "valid"]

    def unique_attacks(self) -> list[AttackResult]:
        """Attacks with duplicate rows collapsed (same slug or normalized title).

        Proposals are deduplicated before writing/scoring; this keeps the
        display from ever rendering a row twice for the same attack, even for
        a report built by hand or from an older run. The first row wins.
        """
        seen: set[str] = set()
        out: list[AttackResult] = []
        for attack in self.attacks:
            keys = {attack.idea.slug, normalize_attack_title(attack.idea.title)}
            keys.discard("")
            if keys & seen:
                continue
            seen |= keys
            out.append(attack)
        return out

    def baseline_for(self, design: str | None) -> dict[str, Any] | None:
        """The no-failure row for ``design``, or None when it was not kept."""
        for row in self.baseline_rows:
            if row.get("design") == design:
                return row
        return None

    def metrics(self) -> pd.DataFrame:
        """Raw metrics: one row per (valid attack, real design)."""
        rows: list[dict[str, Any]] = []
        for attack in self.unique_attacks():
            if attack.status != "valid":
                continue
            for row in attack.rows:
                rows.append(
                    {
                        "attack": attack.idea.slug,
                        "attack_title": attack.idea.title,
                        **row,
                    }
                )
        columns = [
            "attack",
            "attack_title",
            "design",
            "n_runs",
            "true_effect",
            "mean_estimate",
            "bias_pct",
            "false_positive_rate",
            "power",
            "ci_coverage",
            "sd_estimate",
            "runtime_s",
            "note",
        ]
        return pd.DataFrame(rows, columns=columns)

    def ranked(self, score_fn: Any = None, design: str | None = None) -> pd.DataFrame:
        """Attacks ranked by their result on the recommended design only.

        Each attack row is scored against the same design's no-failure
        baseline with ``redteam_score.score_row``: verdict ``broke`` (first,
        highest damage first), then ``held``, then ``couldn't score`` last.
        Other designs' results stay in ``metrics()``. ``score_fn(metrics) ->
        float`` overrides the damage number used for ranking.
        """
        columns = [
            "attack",
            "title",
            "mechanism",
            "design",
            "bias_pct",
            "false_positive_rate",
            "power",
            "ci_coverage",
            "passes",
            "damage",
            "breaks_recommended",
            "verdict",
            "reason",
        ]
        metrics = self.metrics()
        if metrics.empty:
            return pd.DataFrame(columns=columns)
        target = design or self.recommended_design
        baseline = self.baseline_for(target)
        ideas = {attack.idea.slug: attack.idea for attack in self.attacks}
        rows: list[dict[str, Any]] = []
        for slug, group in metrics.groupby("attack", sort=False):
            chosen = group[group["design"] == target]
            idea = ideas[slug]
            if chosen.empty:
                row: dict[str, Any] = {
                    "design": target,
                    "bias_pct": float("nan"),
                    "false_positive_rate": float("nan"),
                    "power": float("nan"),
                    "ci_coverage": float("nan"),
                }
                verdict = {
                    "verdict": COULDN_T_SCORE,
                    "reason": "not scored on the recommended design",
                    "damage": float("nan"),
                    "passes": False,
                }
            else:
                row = chosen.iloc[0].to_dict()
                verdict = score_row(row, baseline)
            damage = (
                float(score_fn(row)) if score_fn is not None else float(verdict["damage"])
            )
            rows.append(
                {
                    "attack": slug,
                    "title": idea.title,
                    "mechanism": idea.mechanism,
                    "design": row["design"],
                    "bias_pct": row["bias_pct"],
                    "false_positive_rate": row["false_positive_rate"],
                    "power": row["power"],
                    "ci_coverage": row["ci_coverage"],
                    "passes": verdict["passes"],
                    "damage": damage,
                    "breaks_recommended": verdict["verdict"] == BROKE,
                    "verdict": verdict["verdict"],
                    "reason": verdict["reason"],
                }
            )
        frame = pd.DataFrame(rows, columns=columns)
        order = {BROKE: 0, HELD: 1, TOO_NOISY: 2, COULDN_T_SCORE: 3}
        frame["_order"] = frame["verdict"].map(order).fillna(3).astype(int)
        frame["_damage_key"] = frame["damage"].fillna(float("-inf"))
        frame = frame.sort_values(
            ["_order", "_damage_key", "attack"], ascending=[True, False, True]
        )
        return frame.drop(columns=["_order", "_damage_key"]).reset_index(drop=True)


# Crash-test verdicts that flag a design as breaking under some problem.
_CRASH_BREAKING_VERDICTS = frozenset({"breaks_at_smallest", "breaks_past", "cant_run"})

# A suggested design must clear the ABSOLUTE pass limits on its own row under
# the attack (no credit for a baseline that already fails) and must not be
# underpowered. summary.py calls power < 0.5 "too small to detect"; we ask more
# (80%) of a design we are actively recommending as the fix.
MIN_POWER_FOR_FIX = 0.8

# Said honestly when no alternative design qualifies as a fix.
NO_FIX_MESSAGE = (
    "No design both holds up and has enough power to detect your effect"
)


def _crash_test_breaks(crash_table: Any, design: str) -> bool:
    """True when the crash test flags ``design`` as breaking anywhere."""
    if crash_table is None or getattr(crash_table, "empty", True):
        return False
    if "design" not in crash_table.columns or "verdict" not in crash_table.columns:
        return False
    rows = crash_table[crash_table["design"] == design]
    return any(str(verdict) in _CRASH_BREAKING_VERDICTS for verdict in rows["verdict"])


def _fix_qualifies(alt_row: Any) -> bool:
    """True when a design qualifies as a fix on its own merits.

    It must pass the absolute pass limits on its own row under the attack
    (``score_row`` with no baseline: a design whose numbers are already
    misleading does not become a fix because the attack barely moved them),
    and its power on that row must reach ``MIN_POWER_FOR_FIX``.
    """
    if not isinstance(alt_row, Mapping) or score_row(alt_row)["verdict"] != HELD:
        return False
    try:
        return float(alt_row.get("power", float("nan"))) >= MIN_POWER_FOR_FIX
    except (TypeError, ValueError):
        return False


def suggest_fix_for_attack(
    report: RedTeamReport,
    attack: AttackResult,
    group_label: str = "",
    crash_table: Any = None,
    risk_ratings: Mapping[str, Mapping[str, object]] | None = None,
) -> str | None:
    """Plain-language fix for a valid attack that broke the recommended design.

    Uses the same attack's rows on the other designs simulated. A design
    qualifies only when it passes the absolute pass limits on its own row
    under the attack (no baseline credit), has power >= ``MIN_POWER_FOR_FIX``
    there, and — with ``crash_table`` and ``risk_ratings`` — has no "Breaks at
    the smallest amount" cell in a crash-test column rated high for this setup
    (``summary.high_risk_breaks``, #30). CUPED is never a fix candidate: it is
    a power booster (variance reduction), not robustness, and when it appears
    to hold under an attack that loses or corrupts treated units that is the
    same artifact that makes it look like an SRM fix — the pre-period
    covariate partly corrects for who dropped out (see
    ``recommend.cuped_power_eligible``).

    - the first qualifying design (in ``report.designs`` order) is suggested:
      "Use Split whole regions — it held against this attack";
    - with ``crash_table`` (the ``crash_test_summary`` DataFrame), prefer a
      qualifying design the crash test does not flag as breaking ("... — it
      held against this attack and holds up in the crash test"); if every
      qualifying design breaks somewhere in the crash test, say so: "... — it
      held against this attack, but it breaks elsewhere (see the crash test)";
    - when no design qualifies (nothing held, everything underpowered, a
      high-rated crash-test break, or only the recommended design was
      simulated), says so honestly: "No design both holds up and has enough
      power to detect your effect";
    - returns None when the attack is not a valid break of the recommended
      design (held, too noisy to tell, couldn't score, rejected, or not
      scored there).

    ``crash_table=None`` keeps the earlier behavior (no crash-test check);
    ``risk_ratings=None`` skips the high-rated-break exclusion.
    """
    if attack.status != "valid":
        return None
    recommended = report.recommended_design
    row = next((r for r in attack.rows if r.get("design") == recommended), None)
    if row is None:
        return None
    if score_row(row, report.baseline_for(recommended))["verdict"] != BROKE:
        return None
    rows_by_design = {r.get("design"): r for r in attack.rows}
    candidates = [design for design in report.designs if design != recommended]
    candidates += [
        design
        for design in rows_by_design
        if design not in candidates and design != recommended
    ]
    # CUPED is never suggested as a fix: it reduces noise, it does not add
    # robustness, and its apparent survival under a data-loss attack is the
    # SRM-masking artifact (see the docstring).
    candidates = [design for design in candidates if design != "cuped"]
    # #30: a design that breaks at the smallest amount of a high-rated risk in
    # the crash test is not a valid fix, however it scored under this attack.
    high_breaks = set(high_risk_breaks(crash_table, risk_ratings))
    candidates = [design for design in candidates if design not in high_breaks]
    survivors: list[str] = []
    for design in candidates:
        alt_row = rows_by_design.get(design)
        if alt_row is None:
            continue
        if _fix_qualifies(alt_row):
            survivors.append(str(design))
    if not survivors:
        return NO_FIX_MESSAGE
    if crash_table is None:
        return f"Use {design_title(survivors[0], group_label)} — it held against this attack"
    healthy = [d for d in survivors if not _crash_test_breaks(crash_table, d)]
    if healthy:
        title = design_title(healthy[0], group_label)
        return (
            f"Use {title} — it held against this attack and holds up in the crash test"
        )
    title = design_title(survivors[0], group_label)
    return (
        f"Use {title} — it held against this attack, but it breaks elsewhere "
        "(see the crash test)"
    )


# A fallback watch line built from the attack's mechanism is clipped to this
# many characters (at a word boundary) so the amber note stays one short line.
WATCH_FALLBACK_CHARS = 120


def _shorten(text: str, limit: int = WATCH_FALLBACK_CHARS) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "…"


def watch_text(attack: AttackResult) -> str:
    """What to check in the data to spot this attack (#16/#21).

    The model's ``how_to_detect`` when it gave one; otherwise the attack's
    mechanism, shortened — a missing detection line never loses the attack.
    """
    how = " ".join(str(getattr(attack.idea, "how_to_detect", "") or "").split())
    return how or _shorten(attack.idea.mechanism)


def no_fix_note(attack: AttackResult) -> str:
    """Amber note when the design broke and no other design is a valid fix.

    "No design avoids this. Watch for it: <how to detect>", plus the
    attack's ``procedure_fix`` when the model gave one (#16/#21).
    """
    note = f"No design avoids this. Watch for it: {watch_text(attack)}"
    fix = " ".join(str(getattr(attack.idea, "procedure_fix", "") or "").split())
    if fix:
        note += f" Procedure fix: {fix}"
    return note


# --------------------------------------------------------------------- propose
def _normalize_slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def normalize_attack_title(text: object) -> str:
    """Lowercase, punctuation and whitespace stripped: the duplicate title key."""
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def normalize_attack_mechanism(text: object) -> str:
    """Lowercase, punctuation and whitespace stripped: the duplicate mechanism key."""
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _duplicate_attack_key(
    title: str, mechanism: str, target_design: str
) -> tuple[str, tuple[str, str]]:
    return (
        normalize_attack_title(title),
        (normalize_attack_mechanism(mechanism), target_design.strip().lower()),
    )


def _library_duplicate(slug: str, title: str, mechanism: str) -> str | None:
    """Name of the library failure this proposal duplicates, or None."""
    if slug in _LIBRARY_SLUGS or slug in _normalize_slugs(FAILURE_LABELS.values()):
        return slug
    tokens = set(slug.split("_"))
    for name, phrases in LIBRARY_FAILURE_KEYWORDS.items():
        if name in tokens:
            return name
        for phrase in phrases:
            pattern = r"\b" + re.escape(phrase) + r"\b"
            if re.search(pattern, f"{title} {mechanism}".lower()):
                return name
    return None


def _normalize_slugs(labels: Any) -> set[str]:
    return {_normalize_slug(str(label)) for label in labels}


def already_tested_failures(results: pd.DataFrame | None) -> list[str]:
    """Failure modes the engine already simulates plus any names in ``results``.

    ``novelty`` is cut (placeholder only), so it stays open as an attack idea.
    """
    from experiment_flight_sim.simulation import REAL_FAILURES

    names = {name for name in REAL_FAILURES if name != "none"}
    if isinstance(results, pd.DataFrame) and "failure" in results.columns:
        names |= {str(value) for value in results["failure"].dropna().unique()}
    names.discard("none")
    return sorted(names)


def build_propose_messages(
    spec: Mapping[str, Any],
    recommended_design: str | None,
    designs: Sequence[str],
    tested_failures: Sequence[str],
    plan_context: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Messages for the strong-model Propose call."""
    tested_lines = []
    for name in tested_failures:
        label = FAILURE_LABELS.get(name, name)
        tested_lines.append(f"- {name}: {label}")
    system = PROPOSE_SYSTEM_PROMPT.format(already_tested="\n".join(tested_lines))
    payload: dict[str, Any] = {
        "spec": dict(spec),
        "recommended_design": recommended_design,
        "designs_evaluated": list(designs),
        "already_tested_failures": list(tested_failures),
    }
    if plan_context:
        context: dict[str, Any] = {}
        for key in ("rationale", "notes"):
            if key in plan_context and plan_context[key] not in (None, "", [], {}):
                context[key] = plan_context[key]
        if context:
            payload["plan_context"] = context
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, indent=2)},
    ]


def parse_attacks(
    payload: Any, limit: int = MAX_IDEAS, target_design: str | None = None
) -> tuple[list[AttackIdea], list[dict[str, str]]]:
    """Keep only well-formed, non-library, non-duplicate attack proposals.

    Returns ``(ideas, rejected)`` where ``rejected`` lists ``{"slug"/"title",
    "reason"}`` for proposals dropped for duplicating a library failure, a
    duplicate proposal (same normalized title, or same failure mechanism for
    the same target design — the first one is kept), or failing schema checks.
    """
    if isinstance(payload, Mapping):
        raw_attacks = payload.get("attacks")
    else:
        raw_attacks = payload
    if not isinstance(raw_attacks, list):
        raise ValueError("proposal payload must contain an 'attacks' list")

    ideas: list[AttackIdea] = []
    rejected: list[dict[str, str]] = []
    seen: set[str] = set()
    seen_titles: set[str] = set()
    seen_mechanisms: set[tuple[str, str]] = set()

    def reject(raw: Any, reason: str) -> None:
        label = ""
        if isinstance(raw, Mapping):
            label = str(raw.get("slug") or raw.get("title") or "")
        rejected.append({"slug": label, "reason": reason})

    for raw in raw_attacks:
        if len(ideas) >= limit:
            break
        if not isinstance(raw, Mapping):
            reject(raw, "attack must be an object")
            continue
        slug_raw = raw.get("slug")
        title = raw.get("title")
        mechanism = raw.get("mechanism")
        intensity_key = raw.get("intensity_key")
        default_intensity = raw.get("default_intensity")
        brief = raw.get("brief")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (slug_raw, title, mechanism, intensity_key, brief)
        ):
            reject(raw, "slug, title, mechanism, intensity_key and brief must be non-empty strings")
            continue
        slug = _normalize_slug(slug_raw)
        if not re.fullmatch(r"[a-z][a-z0-9_]*", slug):
            reject(raw, "slug must be snake_case (letters, digits, underscores)")
            continue
        if slug in seen:
            reject(raw, "duplicate slug")
            continue
        duplicate = _library_duplicate(slug, title.strip(), mechanism.strip())
        if duplicate is not None:
            reject(raw, f"duplicates library failure {duplicate!r}")
            continue
        target = str(
            raw.get("target_design") or raw.get("design") or target_design or ""
        ).strip()
        title_key, mechanism_key = _duplicate_attack_key(title, mechanism, target)
        if title_key in seen_titles or mechanism_key in seen_mechanisms:
            reject(raw, "duplicate attack")
            continue
        seen_titles.add(title_key)
        seen_mechanisms.add(mechanism_key)
        if not re.fullmatch(r"[a-z][a-z0-9_]*", intensity_key.strip()):
            reject(raw, "intensity_key must be snake_case")
            continue
        key = intensity_key.strip()
        if key in RESERVED_SPEC_KEYS:
            reject(raw, f"intensity_key {key!r} is a reserved spec key")
            continue
        if key in _LIBRARY_INTENSITY_KEYS:
            reject(raw, f"intensity_key {key!r} duplicates a library failure's setting")
            continue
        if isinstance(default_intensity, bool):
            reject(raw, "default_intensity must be a positive number")
            continue
        try:
            default = float(default_intensity)
        except (TypeError, ValueError):
            reject(raw, "default_intensity must be a positive number")
            continue
        if not math.isfinite(default) or default <= 0:
            reject(raw, "default_intensity must be a positive number")
            continue
        seen.add(slug)
        how_to_detect = raw.get("how_to_detect")
        procedure_fix = raw.get("procedure_fix")
        ideas.append(
            AttackIdea(
                slug=slug,
                title=title.strip(),
                mechanism=mechanism.strip(),
                intensity_key=key,
                default_intensity=default,
                brief=brief.strip(),
                # Never a rejection reason (#16/#21): missing or empty simply
                # stays empty and the card falls back to the mechanism.
                how_to_detect=(
                    " ".join(how_to_detect.split())
                    if isinstance(how_to_detect, str) else ""
                ),
                procedure_fix=(
                    " ".join(procedure_fix.split())
                    if isinstance(procedure_fix, str) else ""
                ),
                target_design=target,
            )
        )
    return ideas, rejected


def _is_cut_off(response: Any, max_tokens: int) -> bool:
    """True when the reply ran out of token budget before finishing.

    ``finish_reason == "length"`` is the explicit signal; some routed models
    report it without a reason, so a completion count at or above the cap also
    counts as cut off.
    """
    if getattr(response, "finish_reason", None) == "length":
        return True
    completion = getattr(response, "completion_tokens", None)
    return completion is not None and completion >= max_tokens


def _complete_parsed(
    nexus: Any,
    messages: list[dict[str, str]],
    *,
    parse: Any,
    log: Any,
    step: str,
    max_tokens: int,
    retry_note: str,
    cutoff_messages: list[dict[str, str]] | None = None,
    response_format: dict[str, Any] | None = None,
) -> Any:
    """One model call, with the intake-style retry once if parsing fails.

    A reply cut off at ``max_tokens`` (reasoning models can burn the budget on
    hidden reasoning) is retried with double the budget; ``cutoff_messages``
    can replace the retry conversation with a shorter fresh prompt (the writer
    uses this to reset a reasoning loop). An unparseable reply that was not cut
    off (prose) is retried with a corrective user note. The retry is logged as
    its own step. Raises if the retry also fails to parse.
    """
    kwargs: dict[str, Any] = {}
    if response_format is not None:
        kwargs["response_format"] = response_format
    response = nexus.complete(
        messages, log=log, step=step, max_tokens=max_tokens, **kwargs
    )
    try:
        return parse(response.text)
    except ValueError:
        if _is_cut_off(response, max_tokens):
            retry_messages = cutoff_messages if cutoff_messages is not None else messages
            budget = max_tokens * 2
        else:
            retry_messages = [
                *messages,
                {"role": "user", "content": retry_note},
            ]
            budget = max_tokens
        response = nexus.complete(
            retry_messages,
            log=log,
            step=f"{step} (retry)",
            max_tokens=budget,
            **kwargs,
        )
        return parse(response.text)


def propose_attacks(
    spec: Mapping[str, Any],
    recommended_design: str | None,
    designs: Sequence[str],
    tested_failures: Sequence[str],
    *,
    nexus: Any,
    log: Any = None,
    plan_context: Mapping[str, Any] | None = None,
    limit: int = MAX_IDEAS,
) -> tuple[list[AttackIdea], list[dict[str, str]]]:
    """Strong-model propose call; raises on model or parse errors.

    If the reply is valid JSON but every proposal is a library duplicate or
    malformed, asks once more for usable attacks before giving up.
    """
    messages = build_propose_messages(
        spec, recommended_design, designs, tested_failures, plan_context
    )
    ideas, rejected = _complete_parsed(
        nexus,
        messages,
        parse=lambda text: parse_attacks(
            extract_json(text), limit=limit, target_design=recommended_design
        ),
        log=log,
        step="Red team: propose",
        max_tokens=PROPOSE_MAX_TOKENS,
        retry_note=PROPOSE_RETRY_NOTE,
        response_format=JSON_RESPONSE_FORMAT,
    )
    if ideas:
        missing = [idea.slug for idea in ideas if not idea.how_to_detect]
        if not missing:
            return ideas, rejected
        # #16/#21: a missing how_to_detect never costs a valid attack. Ask
        # once more for the same attacks with the field filled in; if it is
        # still missing (or the retry fails), keep the attacks — the card
        # falls back to a watch note built from the mechanism.
        try:
            retry_ideas, _ = _complete_parsed(
                nexus,
                [
                    *messages,
                    {
                        "role": "user",
                        "content": PROPOSE_DETECT_RETRY_NOTE.format(
                            slugs=", ".join(missing)
                        ),
                    },
                ],
                parse=lambda text: parse_attacks(
            extract_json(text), limit=limit, target_design=recommended_design
        ),
                log=log,
                step="Red team: propose (retry)",
                max_tokens=PROPOSE_MAX_TOKENS,
                retry_note=PROPOSE_RETRY_NOTE,
                response_format=JSON_RESPONSE_FORMAT,
            )
        except Exception:  # noqa: BLE001 - keep the attacks we already have
            return ideas, rejected
        by_slug = {idea.slug: idea for idea in retry_ideas}
        merged: list[AttackIdea] = []
        for idea in ideas:
            better = by_slug.get(idea.slug)
            if better is not None and better.how_to_detect:
                merged.append(
                    replace(
                        idea,
                        how_to_detect=better.how_to_detect,
                        procedure_fix=idea.procedure_fix or better.procedure_fix,
                    )
                )
            else:
                merged.append(idea)
        return merged, rejected
    retry_ideas, retry_rejected = _complete_parsed(
        nexus,
        [*messages, {"role": "user", "content": PROPOSE_EMPTY_RETRY_NOTE}],
        parse=lambda text: parse_attacks(
            extract_json(text), limit=limit, target_design=recommended_design
        ),
        log=log,
        step="Red team: propose (retry)",
        max_tokens=PROPOSE_MAX_TOKENS,
        retry_note=PROPOSE_RETRY_NOTE,
        response_format=JSON_RESPONSE_FORMAT,
    )
    return retry_ideas, rejected + retry_rejected


# ----------------------------------------------------------------------- write
def build_attack_messages(
    idea: AttackIdea,
    spec: Mapping[str, Any],
    recommended_design: str | None,
    previous: tuple[str, str] | None = None,
) -> list[dict[str, str]]:
    """Messages for the fast-model attack writer, with retry feedback if any."""
    system = WRITE_SYSTEM_PROMPT.format(example=EXAMPLE_ATTACK.strip())
    payload: dict[str, Any] = {
        "spec": dict(spec),
        "recommended_design": recommended_design,
        "attack": {
            "slug": idea.slug,
            "title": idea.title,
            "mechanism": idea.mechanism,
            "intensity_key": idea.intensity_key,
            "default_intensity": idea.default_intensity,
            "brief": idea.brief,
        },
    }
    user = json.dumps(payload, indent=2)
    if previous is not None:
        code, error = previous
        user += (
            "\n\nYour previous module failed the validation gate.\n"
            f"Error: {error}\n"
            "Previous code:\n```python\n"
            f"{code}\n```\n"
            "Fix the problem and return the complete corrected module."
        )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def extract_code(text: str) -> str:
    """Pull the module source out of a fenced ```python block in a reply.

    Raises ValueError when there is no complete fenced block (prose, or a
    reply cut off mid-module); callers retry once with a bigger budget or a
    corrective note.
    """
    match = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.DOTALL)
    if match and match.group(1).strip():
        return match.group(1).strip()
    if "```" in text:
        raise ValueError("unterminated ```python code block (reply may be cut off)")
    raise ValueError("no ```python code block found in model output")


def _attack_seed(slug: str) -> int:
    return zlib.crc32(slug.encode("utf-8"))


def _describe_failure(outcome: Mapping[str, Any]) -> str:
    status = outcome.get("status", "error")
    error = outcome.get("error")
    if error:
        return f"{status}: {error}"
    return f"attack module {status}"


TIMING_COLUMNS: tuple[str, ...] = (
    "model",
    "calls",
    "seconds",
    "mean_seconds",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
)


def attack_writing_timing(log: Any) -> pd.DataFrame:
    """Observational timing of the attack-writing calls, by served model.

    Groups the ``RoutingLog`` entries for the parallel writer calls ("Red team:
    write <slug>" and "Red team: retry <slug>") by the model the provider
    reports as served, and totals calls, seconds and tokens per model.

    This is NOT a controlled comparison: Nexus Auto chooses the model per
    call, so different calls may be served by different models. Read it as
    "what actually ran", not as an Ultra-fast vs standard benchmark.
    """
    if log is None:
        return pd.DataFrame(columns=list(TIMING_COLUMNS))
    grouped: dict[str, list[Any]] = {}
    for record in log.records:
        if record.step.startswith(("Red team: write ", "Red team: retry ")):
            grouped.setdefault(record.model or "unknown", []).append(record)
    rows: list[dict[str, Any]] = []
    for model, records in grouped.items():
        seconds = sum(record.seconds for record in records)
        rows.append(
            {
                "model": model,
                "calls": len(records),
                "seconds": round(seconds, 3),
                "mean_seconds": round(seconds / len(records), 3),
                "prompt_tokens": sum(record.prompt_tokens or 0 for record in records),
                "completion_tokens": sum(record.completion_tokens or 0 for record in records),
                "total_tokens": sum(record.total_tokens or 0 for record in records),
            }
        )
    frame = pd.DataFrame(rows, columns=list(TIMING_COLUMNS))
    return frame.sort_values(
        ["calls", "seconds", "model"], ascending=[False, False, True]
    ).reset_index(drop=True)


def redteam_timings(report: RedTeamReport, log: Any = None) -> dict[str, float]:
    """Side-box timings for the red team card, in seconds.

    ``invent``, ``write`` (wall time of the parallel writer rounds), ``check``
    (validity gate, including retries) and ``score`` (run against every
    design) come from the report. ``total`` is the whole run — the plain
    wall-clock total, with no one-model-at-a-time comparison (#8). Falls back
    to the routing log when a cached report has no recorded timings.
    """
    timings = dict(report.timings or {})
    if log is not None:
        records = list(log.records)
        if "invent" not in timings:
            timings["invent"] = sum(
                r.seconds for r in records if r.step.startswith("Red team: propose")
            )
        if "write" not in timings:
            timings["write"] = sum(
                r.seconds
                for r in records
                if r.step.startswith(("Red team: write ", "Red team: retry "))
            )
    timings.setdefault("check", 0.0)
    timings.setdefault("score", 0.0)
    if "total" not in timings:
        timings["total"] = (
            timings["invent"] + timings["write"] + timings["check"] + timings["score"]
        )
    return {key: round(float(value), 2) for key, value in timings.items()}


def proposal_model(log: Any) -> str | None:
    """Model Nexus actually served for the attack-proposal call (#14).

    The last "Red team: propose" routing-log record's served model, or None
    when the log has no such record or only the placeholder "auto" (Nexus did
    not report which model ran).
    """
    if log is None:
        return None
    served: str | None = None
    for record in log.records:
        if not record.step.startswith("Red team: propose"):
            continue
        model = str(record.model or "").strip()
        if model and model.lower() != "auto":
            served = model
    return served


def plain_failure_status(error: str | None) -> str:
    """Plain-language status for an attack that was not scored (no jargon)."""
    if is_memory_error(error):
        return MEMORY_ERROR_MESSAGE
    text = (error or "").lower()
    if "moves_results" in text:
        return "Attack didn't change anything"
    if "time limit" in text or "timeout" in text:
        reason = "the module took too long to run"
    elif "code block" in text or "model call failed" in text:
        reason = "the model's reply didn't include a complete module"
    elif "not allowed" in text or "violation" in text:
        reason = "the module tried to use something not allowed"
    elif "no_op_at_zero" in text:
        reason = "the module changed the data even when switched off"
    elif "keeps_columns" in text:
        reason = "the module dropped columns the simulation needs"
    elif "module failed while loading" in text:
        reason = "the module crashed when loaded"
    elif "default intensity" in text:
        reason = "the module crashed when applied"
    elif "runs" in text:
        reason = "the module crashed when run"
    else:
        reason = "the module failed the automatic checks"
    return f"Couldn't write a working attack — {reason}"


def plain_attack_status(
    attack: AttackResult,
    recommended_design: str | None,
    design_label: str | None = None,
    baseline: Mapping[str, Any] | None = None,
) -> str:
    """One plain-language line for one attack against the recommended design.

    Uses the same verdict as ``RedTeamReport.ranked`` (scored against the
    design's no-failure ``baseline`` row when given).
    """
    if attack.status != "valid":
        return plain_failure_status(attack.error)
    row = next((r for r in attack.rows if r.get("design") == recommended_design), None)
    if row is None:
        return "Not scored on the recommended design"
    verdict = score_row(row, baseline)
    if verdict["verdict"] == BROKE:
        return f"Broke the design: {verdict['reason']}"
    if verdict["verdict"] == HELD:
        return "Design held up"
    if verdict["verdict"] == TOO_NOISY:
        return f"Too noisy to tell — {verdict['reason']}"
    return f"Couldn't be scored — {verdict['reason']}"


def plain_summary(report: RedTeamReport, design_label: str | None = None) -> str:
    """Lead sentence: blind spots found in the recommended design (#16/#21).

    Uses the same wording as the results-page headline: attacks that broke
    the recommended design are "blind spots — things to monitor during your
    test", not verdicts on the design.
    """
    unique = report.unique_attacks() if hasattr(report, "unique_attacks") else report.attacks
    total = len(unique)
    label = design_label or report.recommended_design or "the recommended design"
    scored = [attack for attack in unique if attack.status == "valid"]
    baseline_for = getattr(report, "baseline_for", None)
    baseline = baseline_for(report.recommended_design) if callable(baseline_for) else None
    broke = 0
    for attack in scored:
        row = next(
            (r for r in attack.rows if r.get("design") == report.recommended_design),
            None,
        )
        if row is not None and score_row(row, baseline)["verdict"] == BROKE:
            broke += 1
    if not scored:
        return f"None of the {total} proposed attacks could be scored."
    if broke == 0:
        return (
            f"No blind spots found: none of the {total} attacks broke the "
            f"recommended design ({label})."
        )
    spots = "blind spot" if broke == 1 else "blind spots"
    return (
        f"{broke} {spots} found: things to monitor during your test "
        f"({broke} of {total} attacks broke the recommended design, {label})."
    )


# ------------------------------------------------------------------- main loop
def run_red_team(
    spec: Mapping[str, Any],
    recommended_design: str | None,
    designs: Sequence[str],
    results: pd.DataFrame | None = None,
    *,
    nexus: Any = None,
    log: Any = None,
    plan_context: Mapping[str, Any] | None = None,
    n_attacks: int = DEFAULT_N_ATTACKS,
    n_runs: int = DEFAULT_N_RUNS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    run_timeout_s: float = RUN_TIMEOUT_S,
    seed: int = 42,
) -> RedTeamReport:
    """Run the red team loop headlessly.

    Parameters
    ----------
    spec, recommended_design, designs, results:
        The experiment spec, the design Recommend picked, the designs
        simulated, and the results grid (used only to list failure modes the
        grid already covered).
    nexus:
        Object with ``complete(messages, *, log=..., step=...)`` (normally
        ``NexusClient``). ``None`` returns an unavailable report.
    plan_context:
        Optional Plan output (``{"rationale": ..., "notes": ...}``) passed to
        the propose prompt when present.
    n_attacks, n_runs, max_retries, run_timeout_s:
        Defaults: 5 attacks, 100 runs per (attack, design), 2 retries, 30 s per
        module in the isolated runner (containment, not a budget: every
        proposed attack is written, gated and scored).
    """
    from experiment_flight_sim.simulation import REAL_DESIGNS

    designs_list = list(designs)
    baseline_rows: list[dict[str, Any]] = []
    if results is not None and not results.empty and "failure" in results.columns:
        baseline_rows = results[results["failure"] == "none"].to_dict("records")
    base_report = dict(
        recommended_design=recommended_design,
        designs=designs_list,
        n_runs=n_runs,
        seed=seed,
        baseline_rows=baseline_rows,
    )
    if nexus is None:
        return RedTeamReport(
            status="unavailable",
            reason="no model available",
            source="unavailable",
            **base_report,
        )
    if n_attacks < 1 or n_runs < 1 or max_retries < 0:
        raise ValueError("n_attacks and n_runs must be positive; max_retries >= 0")

    tested = already_tested_failures(results)
    started = time.perf_counter()
    try:
        ideas, rejected_ideas = propose_attacks(
            spec,
            recommended_design,
            designs_list,
            tested,
            nexus=nexus,
            log=log,
            plan_context=plan_context,
            limit=min(int(n_attacks), MAX_IDEAS),
        )
    except Exception as exc:  # noqa: BLE001 - report unavailable rather than crash
        return RedTeamReport(
            status="unavailable",
            reason=f"propose call failed: {type(exc).__name__}: {exc}",
            source="unavailable",
            **base_report,
        )
    invent_seconds = time.perf_counter() - started
    if not ideas:
        return RedTeamReport(
            status="unavailable",
            reason="model proposed no usable attacks",
            rejected_ideas=rejected_ideas,
            source="unavailable",
            timings={
                "invent": round(invent_seconds, 3),
                "total": round(time.perf_counter() - started, 3),
            },
            **base_report,
        )

    real_designs = [d for d in designs_list if d in REAL_DESIGNS]
    skipped_designs = [d for d in designs_list if d not in REAL_DESIGNS]
    if recommended_design in REAL_DESIGNS:
        gate_design = str(recommended_design)
    elif real_designs:
        gate_design = real_designs[0]
    else:
        return RedTeamReport(
            status="unavailable",
            reason="no simulated design available for the validation gate",
            ideas=ideas,
            rejected_ideas=rejected_ideas,
            skipped_designs=skipped_designs,
            source="unavailable",
            **base_report,
        )

    from experiment_flight_sim.redteam_sandbox import run_isolated

    outcomes: dict[str, AttackResult] = {}
    attempts = {idea.slug: 0 for idea in ideas}
    feedback: dict[str, tuple[str, str]] = {}
    pending = list(ideas)

    def _write(idea: AttackIdea) -> Any:
        step = (
            f"Red team: write {idea.slug}"
            if attempts[idea.slug] == 0
            else f"Red team: retry {idea.slug}"
        )
        return _complete_parsed(
            nexus,
            build_attack_messages(idea, spec, gate_design, feedback.get(idea.slug)),
            parse=extract_code,
            log=log,
            step=step,
            max_tokens=WRITE_MAX_TOKENS,
            retry_note=WRITE_RETRY_NOTE,
            cutoff_messages=build_mini_attack_messages(idea, spec, gate_design),
        )

    write_seconds = 0.0
    check_seconds = 0.0
    score_seconds = 0.0
    for round_index in range(max_retries + 1):
        if not pending:
            break

        # Model calls run in parallel (network-bound, cheap on the 1 GB box).
        responses: dict[str, tuple[Any, str | None]] = {}
        write_started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=min(WRITER_THREADS, len(pending))) as pool:
            futures = {pool.submit(_write, idea): idea for idea in pending}
            for future in as_completed(futures):
                idea = futures[future]
                try:
                    responses[idea.slug] = (future.result(), None)
                except Exception as exc:  # noqa: BLE001 - retry or reject this attack
                    responses[idea.slug] = (None, f"{type(exc).__name__}: {exc}")
        write_seconds += time.perf_counter() - write_started

        # Gate and score run one module at a time (one spawned runner worker).
        next_pending: list[AttackIdea] = []
        for idea in pending:
            attempts[idea.slug] += 1
            response, call_error = responses[idea.slug]
            if call_error is not None:
                error = f"model call failed: {call_error}"
                previous_code = feedback.get(idea.slug, ("", ""))[0]
                feedback[idea.slug] = (previous_code, error)
                if round_index < max_retries:
                    next_pending.append(idea)
                else:
                    outcomes[idea.slug] = AttackResult(
                        idea,
                        "rejected",
                        source=previous_code or None,
                        attempts=attempts[idea.slug],
                        error=error,
                    )
                continue

            code = response
            isolated_started = time.perf_counter()
            outcome = run_isolated(
                code,
                f"redteam_attack_{idea.slug}",
                spec,
                real_designs,
                gate_design,
                n_runs,
                seed,
                _attack_seed(idea.slug),
                timeout_s=run_timeout_s,
            )
            inner = outcome.get("timings") or {}
            if "check" in inner and "score" in inner:
                check_seconds += float(inner["check"])
                score_seconds += float(inner["score"])
            else:
                # Rejected / timed out before scoring: count it as check time.
                check_seconds += time.perf_counter() - isolated_started
            if outcome.get("status") == "ok":
                outcomes[idea.slug] = AttackResult(
                    idea,
                    "valid",
                    source=code,
                    attempts=attempts[idea.slug],
                    checks=outcome.get("checks", {}),
                    rows=outcome.get("rows", []),
                )
                continue

            error = _describe_failure(outcome)
            feedback[idea.slug] = (code, error)
            if round_index < max_retries:
                next_pending.append(idea)
            else:
                outcomes[idea.slug] = AttackResult(
                    idea,
                    "rejected",
                    source=code,
                    attempts=attempts[idea.slug],
                    checks=outcome.get("checks", {}),
                    error=error,
                )
        pending = next_pending

    for idea in pending:  # safety net: should be empty after the loop
        outcomes.setdefault(
            idea.slug,
            AttackResult(
                idea,
                "rejected",
                attempts=attempts[idea.slug],
                error="retry limit reached",
            ),
        )

    return RedTeamReport(
        status="ok",
        ideas=ideas,
        attacks=[outcomes[idea.slug] for idea in ideas],
        rejected_ideas=rejected_ideas,
        skipped_designs=skipped_designs,
        timings={
            "invent": round(invent_seconds, 3),
            "write": round(write_seconds, 3),
            "check": round(check_seconds, 3),
            "score": round(score_seconds, 3),
            "total": round(time.perf_counter() - started, 3),
        },
        **base_report,
    )
