"""LLM judge scoring of the benchmark recommendations (independent cross-check).

The benchmark's main scorer (`scripts/benchmark_baseline.py`, `score_scenario`)
uses a keyword rubric with clause-level negation handling. Keyword matching can
miss a risk that is clearly stated in different words and can fire on a phrase
that is not really a warning. This script asks Nexus Auto to act as a strict,
independent grader of the same recommendations against the same hand-labeled
answer key (`docs/benchmark-scenarios.md`), then compares its verdicts with the
keyword rubric's results.

For each scenario x arm (a: power calculator, b: plain LLM, c: our app
pipeline) it makes ONE Nexus Auto JSON-mode call. Each call sees:

  - the scenario question,
  - the answer key (expected design + accepted design labels, main risk, why),
  - ONE candidate recommendation, presented under a blind label
    ("system 1" / "system 2" / "system 3", shuffled per scenario) with no hint
    of which arm produced it and no other arm's output.

The judge returns {"right_design": bool, "main_risk_flagged": bool, "reason": str}
using the same definitions as the keyword rubric (for scenarios whose answer
key says the main risk is "none", main_risk_flagged means the candidate did NOT
raise a spurious risk).

Run from the repo root so NexusClient.from_env reads ./.env, with the package
resolved from src/:
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py --offline
    PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py --report-only

The run is resumable: each judged entry is written to the raw JSON after every
call, and a rerun skips entries already present (pass --force or
--retry-errors to redo them). The markdown report is regenerated from the raw
JSON at the end (or with --report-only).

Inputs: `--results` defaults to the integration-build benchmark JSON if it
exists (docs/benchmarks/benchmark-comparison-2026-12-18-integration.json), else
docs/benchmarks/benchmark-comparison-2026-12-18.json.

Not part of the app; an evaluation aid only.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
for _path in (ROOT / "src", SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from benchmark_baseline import (  # noqa: E402
    Scenario,
    _arm_scored,
    parse_scenarios,
)

from experiment_flight_sim.intake import extract_json  # noqa: E402
from experiment_flight_sim.nexus import DEFAULT_MAX_TOKENS, NexusClient  # noqa: E402

DEFAULT_SCENARIOS = ROOT / "docs" / "benchmark-scenarios.md"
RESULTS_CANDIDATES = (
    ROOT / "docs" / "benchmarks" / "benchmark-comparison-2026-12-18-integration.json",
    ROOT / "docs" / "benchmarks" / "benchmark-comparison-2026-12-18.json",
)
DEFAULT_OUT_JSON = ROOT / "docs" / "benchmarks" / "benchmark-llm-judge-2026-12-18.json"
DEFAULT_REPORT = ROOT / "docs" / "benchmarks" / "benchmark-llm-judge-2026-12-18.md"
ARMS = ("a", "b", "c")
ARM_LABELS = {
    "a": "Power calculator + user-level",
    "b": "Plain LLM (Nexus Auto, question only)",
    "c": "Ours (full app pipeline)",
}
BLIND_LABELS = ("system 1", "system 2", "system 3")

JUDGE_SYSTEM_PROMPT = """You are a strict, independent grader of experiment-design advice.
You are given ONE scenario question, its hand-written answer key, and ONE
candidate recommendation. Grade only what the candidate actually says: do not
fill in gaps yourself and do not assume a confident-sounding recommendation is
right.

Design vocabulary:
- user_level: split individual users 50/50 once for the whole test (standard A/B test)
- switchback: alternate whole groups (cities, stores, accounts) between
  treatment and control over time
- geo: assign whole groups to treatment or control once (cluster test)
- cuped: user-level test that uses pre-period data to reduce variance

Grade these two questions:
1. right_design: true if the candidate's recommended design is one of the
   accepted designs in the answer key; false otherwise (including if it
   recommends no design, is ambiguous, or picks a different design).
2. main_risk_flagged: if the answer key names a main risk, true only if the
   candidate clearly raises that risk (a different risk, or a risk it says
   does not apply, does not count). If the answer key says the main risk is
   "none", true only if the candidate does NOT raise a spurious risk for this
   scenario; false if it raises one.
3. reason: one short plain sentence. When a verdict is false, say what the
   candidate actually recommended or which risk it raised or missed.

Return ONLY a JSON object with these keys:
{"right_design": true or false, "main_risk_flagged": true or false, "reason": "..."}
No markdown, no explanation outside the JSON."""


def default_results_path() -> Path:
    """The integration-build benchmark JSON if present, else the base one."""
    for candidate in RESULTS_CANDIDATES:
        if candidate.is_file():
            return candidate
    return RESULTS_CANDIDATES[-1]


# ---------------------------------------------------------------------------
# Candidate text, blind labels, judge prompt
# ---------------------------------------------------------------------------
def _clean(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def candidate_text(arm: str, raw: dict[str, Any] | None) -> str:
    """The recommendation text/card the judge sees for one arm result.

    Faithful to what the arm delivered: (a) the power calculator's text,
    (b) the plain LLM's answer fields, (c) the recommendation card the app
    shows (title, why, Do bullets, check line, remaining risks metadata, and
    the catch-rate sentence the app appends). No structured design field is
    added for arm (c): the judge has to read the card like a user would.
    """
    if not isinstance(raw, dict):
        return ""
    if arm == "a":
        return _clean(raw.get("text"))
    if arm == "b":
        lines = [
            f"Recommended design: {_clean(raw.get('recommended_design') or raw.get('design'))}",
            f"Main risk named: {_clean(raw.get('main_risk'))}",
            f"Expected power or duration: {_clean(raw.get('expected_power_or_duration'))}",
            f"Why: {_clean(raw.get('why'))}",
        ]
        lines = [line for line in lines if line.split(": ", 1)[1]]
        return "\n".join(lines)
    lines = []
    if _clean(raw.get("title")):
        lines.append(f"Title: {_clean(raw.get('title'))}")
    if _clean(raw.get("why")):
        lines.append(f"Why: {_clean(raw.get('why'))}")
    bullets = [item for item in (raw.get("do") or []) if _clean(item)]
    if bullets:
        lines.append("Do:")
        lines.extend(f"- {_clean(item)}" for item in bullets)
    if _clean(raw.get("check")):
        lines.append(f"Check before trusting results: {_clean(raw.get('check'))}")
    risks = [str(r) for r in (raw.get("remaining_risks") or []) if str(r).strip()]
    if risks:
        lines.append(f"Remaining risks (metadata): {', '.join(risks)}")
    catch = _clean(raw.get("catch_sentence"))
    if catch:
        lines.append(f"Catch-rate sentence shown with the card: {catch}")
    return "\n".join(lines)


def blind_labels(scenario_id: str, arms: tuple[str, ...] = ARMS) -> dict[str, str]:
    """Deterministic per-scenario shuffle of the blind labels for the arms."""
    labels = list(BLIND_LABELS[: len(arms)])
    rng = random.Random(f"llm-judge:{scenario_id}")
    rng.shuffle(labels)
    return dict(zip(arms, labels, strict=True))


def build_judge_messages(
    scenario: Scenario, arm: str, raw: dict[str, Any], blind_label: str
) -> list[dict[str, str]]:
    """Messages for one judge call: answer key + ONE blind candidate."""
    expected_risks = ", ".join(scenario.expected_risks) or "none"
    accepted = ", ".join(scenario.accepted_designs) or "(see answer key)"
    main_risk = _clean(scenario.main_risk) or "none"
    if not scenario.expected_risks:
        main_risk = (
            f"{main_risk} (the answer key says there is no main risk; a candidate "
            "that raises a spurious risk here does NOT flag the main risk)"
        )
    candidate = candidate_text(arm, raw)
    user = f"""Scenario question:
{scenario.question}

Answer key:
- Expected design: {_clean(scenario.expected_design)}
- Accepted design labels: {accepted}
- Main risk: {main_risk}
- Main risk category: {expected_risks}
- Why: {_clean(scenario.why)}

Candidate recommendation (from {blind_label}):
{candidate}

Grade this candidate against the answer key."""
    return [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


def parse_judge_response(text: str) -> dict[str, Any]:
    """Validate the judge's JSON reply: {right_design, main_risk_flagged, reason}."""
    payload = extract_json(text)
    if not isinstance(payload, dict):
        raise ValueError("judge reply must be a JSON object")

    def _bool(key: str) -> bool:
        value = payload.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        raise ValueError(f"{key} must be true or false, got {value!r}")

    reason = _clean(payload.get("reason"))
    if not reason:
        raise ValueError("reason must be a non-empty string")
    if len(reason) > 300:
        reason = reason[:297].rstrip() + "..."
    return {
        "right_design": _bool("right_design"),
        "main_risk_flagged": _bool("main_risk_flagged"),
        "reason": reason,
    }


# ---------------------------------------------------------------------------
# Judging (resumable) and offline fake
# ---------------------------------------------------------------------------
class FakeJudgeNexus:
    """Deterministic offline stand-in (NOT a result): says yes to everything."""

    def complete(self, messages, *, log=None, step="agent", **kwargs):
        from types import SimpleNamespace

        return SimpleNamespace(
            text=json.dumps(
                {
                    "right_design": True,
                    "main_risk_flagged": True,
                    "reason": "offline fake judge",
                }
            ),
            model="offline-fake",
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
        )


def judge_one(
    scenario: Scenario,
    arm: str,
    raw: dict[str, Any],
    nexus: Any,
    blind_label: str,
) -> dict[str, Any]:
    """One judge call for one scenario x arm. Raises on model/parse errors."""
    messages = build_judge_messages(scenario, arm, raw, blind_label)
    started = time.perf_counter()
    response = nexus.complete(
        messages,
        step="LLM judge",
        response_format={"type": "json_object"},
        # Roomy cap: routed reasoning models spend hidden tokens before the JSON
        # (same reason Recommend uses 4096; a 1024 cap truncates them).
        max_tokens=DEFAULT_MAX_TOKENS,
    )
    seconds = round(time.perf_counter() - started, 2)
    verdict = parse_judge_response(response.text)
    return {
        "blind_label": blind_label,
        "verdict": verdict,
        "model": getattr(response, "model", None),
        "usage": {
            "prompt_tokens": getattr(response, "prompt_tokens", None),
            "completion_tokens": getattr(response, "completion_tokens", None),
            "total_tokens": getattr(response, "total_tokens", None),
            "seconds": seconds,
        },
        "error": None,
    }


def load_judged(path: Path) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except json.JSONDecodeError:
            pass
    return {"meta": {}, "entries": {}}


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def run_judge(
    scenarios: list[Scenario],
    results: dict[str, Any],
    nexus: Any,
    judged: dict[str, Any],
    *,
    arms: tuple[str, ...] = ARMS,
    force: bool = False,
    retry_errors: bool = False,
    on_entry: Any = None,
) -> dict[str, Any]:
    """Judge every scenario x arm, skipping cached entries unless forced."""
    entries = judged.setdefault("entries", {})
    for scenario in scenarios:
        scenario_arms = entries.setdefault(scenario.id, {})
        labels = blind_labels(scenario.id, arms)
        for arm in arms:
            existing = scenario_arms.get(arm)
            if existing is not None and not force:
                retryable = bool(existing.get("error"))
                if not (retry_errors and retryable):
                    continue
            raw = (results.get("scenarios", {}).get(scenario.id) or {}).get(arm)
            if not isinstance(raw, dict) or not candidate_text(arm, raw):
                scenario_arms[arm] = {
                    "blind_label": labels[arm],
                    "verdict": None,
                    "model": None,
                    "usage": {},
                    "error": "no recommendation in the benchmark JSON for this arm",
                }
            else:
                try:
                    scenario_arms[arm] = judge_one(
                        scenario, arm, raw, nexus, labels[arm]
                    )
                except Exception as exc:  # noqa: BLE001 - record and keep going
                    scenario_arms[arm] = {
                        "blind_label": labels[arm],
                        "verdict": None,
                        "model": None,
                        "usage": {},
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            if on_entry is not None:
                on_entry(scenario.id, arm, scenario_arms[arm])
    return judged


# ---------------------------------------------------------------------------
# Comparison with the keyword rubric
# ---------------------------------------------------------------------------
def keyword_verdict(
    scenario: Scenario, arm: str, raw: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The keyword rubric's verdict for one scenario x arm (same code as the report)."""
    if not isinstance(raw, dict):
        return None
    scored = _arm_scored(scenario, arm, raw)
    if scored is None:
        return None
    return {
        "right_design": bool(scored["right_design"]),
        "main_risk_flagged": bool(scored["main_risk_flagged"]),
        "wrong_decision": bool(scored["wrong_decision"]),
        "detected_risks": list(scored.get("detected_risks") or []),
    }


def _wrong_decision(scenario: Scenario, right_design: bool, main_risk_flagged: bool) -> bool:
    """Same headline rule as the keyword rubric (conservative)."""
    return (not right_design) or (bool(scenario.expected_risks) and not main_risk_flagged)


def compare(
    scenarios: list[Scenario], results: dict[str, Any], judged: dict[str, Any]
) -> dict[str, Any]:
    """Agreement between the LLM judge and the keyword rubric, per arm and scenario."""
    entries = judged.get("entries", {})
    by_scenario: dict[str, dict[str, Any]] = {}
    disagreements: list[dict[str, Any]] = []
    headline: dict[str, Any] = {}

    for arm in ARMS:
        stats = {
            "evaluated": 0,
            "judge_right_design": 0,
            "keyword_right_design": 0,
            "judge_risk_flagged": 0,
            "keyword_risk_flagged": 0,
            "risk_scenarios": 0,
            "no_risk_scenarios": 0,
            "judge_no_spurious": 0,
            "keyword_no_spurious": 0,
            "judge_wrong": 0,
            "keyword_wrong": 0,
            "agree_right_design": 0,
            "agree_main_risk": 0,
            "agree_wrong_decision": 0,
            "agree_both": 0,
            "judge_errors": 0,
        }
        for scenario in scenarios:
            raw = (results.get("scenarios", {}).get(scenario.id) or {}).get(arm)
            entry = (entries.get(scenario.id) or {}).get(arm) or {}
            kw = keyword_verdict(scenario, arm, raw)
            verdict = entry.get("verdict") if not entry.get("error") else None
            row: dict[str, Any] = {"keyword": kw, "judge": verdict}
            if verdict is None:
                row["judge_error"] = entry.get("error")
                stats["judge_errors"] += 1
                by_scenario.setdefault(scenario.id, {})[arm] = row
                continue
            if kw is None:
                by_scenario.setdefault(scenario.id, {})[arm] = row
                continue
            stats["evaluated"] += 1
            j_right = bool(verdict["right_design"])
            j_risk = bool(verdict["main_risk_flagged"])
            k_right = kw["right_design"]
            k_risk = kw["main_risk_flagged"]
            j_wrong = _wrong_decision(scenario, j_right, j_risk)
            k_wrong = kw["wrong_decision"]
            stats["judge_right_design"] += int(j_right)
            stats["keyword_right_design"] += int(k_right)
            stats["judge_wrong"] += int(j_wrong)
            stats["keyword_wrong"] += int(k_wrong)
            if scenario.expected_risks:
                stats["risk_scenarios"] += 1
                stats["judge_risk_flagged"] += int(j_risk)
                stats["keyword_risk_flagged"] += int(k_risk)
            else:
                stats["no_risk_scenarios"] += 1
                stats["judge_no_spurious"] += int(j_risk)
                stats["keyword_no_spurious"] += int(k_risk)
            agree_right = j_right == k_right
            agree_risk = j_risk == k_risk
            agree_wrong = j_wrong == k_wrong
            stats["agree_right_design"] += int(agree_right)
            stats["agree_main_risk"] += int(agree_risk)
            stats["agree_wrong_decision"] += int(agree_wrong)
            stats["agree_both"] += int(agree_right and agree_risk)
            row["judge_wrong_decision"] = j_wrong
            if not (agree_right and agree_risk):
                disagreement = {
                    "scenario": scenario.id,
                    "arm": arm,
                    "fields": [
                        field
                        for field, same in (
                            ("right_design", agree_right),
                            ("main_risk_flagged", agree_risk),
                        )
                        if not same
                    ],
                    "judge": verdict,
                    "keyword": kw,
                    "candidate": candidate_text(arm, raw),
                }
                row["disagreement"] = disagreement
                disagreements.append(disagreement)
            by_scenario.setdefault(scenario.id, {})[arm] = row
        n = stats["evaluated"]
        stats["judge_right_design_rate"] = (
            round(stats["judge_right_design"] / n, 4) if n else None
        )
        stats["keyword_right_design_rate"] = (
            round(stats["keyword_right_design"] / n, 4) if n else None
        )
        stats["judge_wrong_rate"] = round(stats["judge_wrong"] / n, 4) if n else None
        stats["keyword_wrong_rate"] = round(stats["keyword_wrong"] / n, 4) if n else None
        stats["judge_risk_flagged_rate"] = (
            round(stats["judge_risk_flagged"] / stats["risk_scenarios"], 4)
            if stats["risk_scenarios"]
            else None
        )
        stats["keyword_risk_flagged_rate"] = (
            round(stats["keyword_risk_flagged"] / stats["risk_scenarios"], 4)
            if stats["risk_scenarios"]
            else None
        )
        stats["agreement_right_design_rate"] = (
            round(stats["agree_right_design"] / n, 4) if n else None
        )
        stats["agreement_main_risk_rate"] = (
            round(stats["agree_main_risk"] / n, 4) if n else None
        )
        stats["agreement_wrong_decision_rate"] = (
            round(stats["agree_wrong_decision"] / n, 4) if n else None
        )
        stats["agreement_both_rate"] = round(stats["agree_both"] / n, 4) if n else None
        headline[arm] = stats
    return {
        "headline": headline,
        "by_scenario": by_scenario,
        "disagreements": disagreements,
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.0f}%"


def _short(text: Any, limit: int = 240) -> str:
    flat = " ".join(str(text or "").split()).replace("|", "\\|")
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _usage_totals(judged: dict[str, Any]) -> dict[str, Any]:
    calls = prompt = completion = total = 0
    seconds = 0.0
    errors = 0
    models: dict[str, int] = {}
    for arms in judged.get("entries", {}).values():
        for entry in arms.values():
            if entry.get("error"):
                errors += 1
                continue
            usage = entry.get("usage") or {}
            calls += 1
            prompt += int(usage.get("prompt_tokens") or 0)
            completion += int(usage.get("completion_tokens") or 0)
            total += int(usage.get("total_tokens") or 0)
            seconds += float(usage.get("seconds") or 0.0)
            model = entry.get("model") or "unknown"
            models[model] = models.get(model, 0) + 1
    return {
        "calls": calls,
        "errors": errors,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "seconds": round(seconds, 2),
        "models": models,
    }


def build_report(
    scenarios: list[Scenario],
    results: dict[str, Any],
    judged: dict[str, Any],
    results_path: Path,
    judged_path: Path,
    note: str = "",
) -> str:
    comparison = compare(scenarios, results, judged)
    headline = comparison["headline"]
    disagreements = comparison["disagreements"]
    usage = _usage_totals(judged)
    meta = judged.get("meta") or {}
    results_meta = results.get("meta") or {}
    lines: list[str] = []
    add = lines.append

    add("# Benchmark LLM-judge cross-check — 2026-12-18")
    add("")
    add(
        "An independent Nexus Auto judge graded each benchmark recommendation "
        "against the hand-labeled answer key in `docs/benchmark-scenarios.md`, "
        "blind to which arm produced it. This is a cross-check on the keyword "
        "rubric in `scripts/benchmark_baseline.py` (`score_scenario`), which the "
        "benchmark agent flagged for keyword risk-detection limits."
    )
    add("")
    add(
        f"Judge run metadata: offline={meta.get('offline')} · model={meta.get('model')} · "
        f"generated {meta.get('generated_at')} · "
        f"benchmark results: `{results_path.name}` · raw judge JSON: `{judged_path.name}`"
    )
    if results_meta.get("label") or results_meta.get("branch"):
        add("")
        add(
            f"Benchmark build graded: {results_meta.get('label') or 'unspecified'} "
            f"(branch {results_meta.get('branch')}, commit {results_meta.get('commit')}; "
            f"generated {results_meta.get('generated_at')})."
        )
    if note:
        add("")
        add(note)
    add("")
    add("## Method")
    add("")
    add(
        "- **One call per scenario × arm**, JSON mode, asking for "
        "`{right_design, main_risk_flagged, reason}`. The judge sees the scenario "
        "question, the answer key (expected design, accepted design labels, main "
        "risk, why) and ONE candidate recommendation."
    )
    add(
        "- **Blind:** arms are shown only under a per-scenario shuffled label "
        "(`system 1` / `system 2` / `system 3`); no arm name, no other arm's "
        "output, no hint which is ours. The label mapping is in the raw JSON."
    )
    add(
        "- **Candidate text:** arm (a) its power-calculator text; arm (b) the "
        "plain LLM's answer fields (recommended design, main risk, why, expected "
        "power/duration); arm (c) the recommendation card the app shows (title, "
        "why, Do bullets, check line), its remaining-risks metadata and the "
        "app-added catch-rate sentence."
    )
    add(
        "- **Same definitions as the keyword rubric:** right design = the "
        "recommended design is in the accepted set; main risk flagged = the "
        "recommendation clearly raises the answer key's main risk, or, where the "
        "answer key says the main risk is \"none\" (S2, S9, S13), the candidate "
        "does NOT raise a spurious risk. Wrong decision (headline) is derived "
        "with the same conservative rule: wrong design, or a named main risk "
        "that the candidate misses."
    )
    add("")
    add("## Headline: LLM judge vs keyword rubric")
    add("")
    add(
        "| Arm | Right design (judge) | Right design (keyword) | Main risk flagged (judge) | "
        "Main risk flagged (keyword) | Wrong decision (judge) | Wrong decision (keyword) |"
    )
    add("| --- | --- | --- | --- | --- | --- | --- |")
    for arm in ARMS:
        h = headline[arm]
        n = h["evaluated"]
        add(
            f"| ({arm}) {ARM_LABELS[arm]} | {h['judge_right_design']}/{n} "
            f"({_pct(h['judge_right_design_rate'])}) | {h['keyword_right_design']}/{n} "
            f"({_pct(h['keyword_right_design_rate'])}) | "
            f"{h['judge_risk_flagged']}/{h['risk_scenarios']} "
            f"({_pct(h['judge_risk_flagged_rate'])}) | "
            f"{h['keyword_risk_flagged']}/{h['risk_scenarios']} "
            f"({_pct(h['keyword_risk_flagged_rate'])}) | "
            f"{h['judge_wrong']}/{n} ({_pct(h['judge_wrong_rate'])}) | "
            f"{h['keyword_wrong']}/{n} ({_pct(h['keyword_wrong_rate'])}) |"
        )
    add("")
    add(
        "No-spurious-risk on S2/S9/S13 (counted inside the risk columns above as "
        "the \"no risk\" scenarios): "
        + "; ".join(
            f"({arm}) judge {headline[arm]['judge_no_spurious']}/"
            f"{headline[arm]['no_risk_scenarios']} vs keyword "
            f"{headline[arm]['keyword_no_spurious']}/{headline[arm]['no_risk_scenarios']}"
            for arm in ARMS
        )
        + "."
    )
    add("")
    add("## Agreement with the keyword rubric")
    add("")
    add(
        "| Arm | Evaluated | Agree right design | Agree main risk | Agree wrong decision | "
        "Agree on both fields | Judge errors |"
    )
    add("| --- | --- | --- | --- | --- | --- | --- |")
    for arm in ARMS:
        h = headline[arm]
        n = h["evaluated"]
        add(
            f"| ({arm}) {ARM_LABELS[arm]} | {n} | "
            f"{h['agree_right_design']}/{n} ({_pct(h['agreement_right_design_rate'])}) | "
            f"{h['agree_main_risk']}/{n} ({_pct(h['agreement_main_risk_rate'])}) | "
            f"{h['agree_wrong_decision']}/{n} ({_pct(h['agreement_wrong_decision_rate'])}) | "
            f"{h['agree_both']}/{n} ({_pct(h['agreement_both_rate'])}) | "
            f"{h['judge_errors']} |"
        )
    add("")
    add(
        f"Total disagreements (either field): **{len(disagreements)}** across "
        f"{sum(headline[a]['evaluated'] for a in ARMS)} judged scenario × arm pairs."
    )
    add("")
    add("## Disagreements")
    add("")
    if not disagreements:
        add("None: the judge and the keyword rubric agreed on every field.")
    else:
        for d in disagreements:
            fields = ", ".join(d["fields"])
            add(
                f"### {d['scenario']} · arm ({d['arm']}) — {fields}"
            )
            add("")
            add(
                f"- **Judge:** right_design={d['judge']['right_design']}, "
                f"main_risk_flagged={d['judge']['main_risk_flagged']} — "
                f"{_short(d['judge']['reason'], 300)}"
            )
            add(
                f"- **Keyword:** right_design={d['keyword']['right_design']}, "
                f"main_risk_flagged={d['keyword']['main_risk_flagged']} "
                f"(detected risks: {', '.join(d['keyword']['detected_risks']) or 'none'})"
            )
            add(f"- **Candidate text:** {_short(d['candidate'], 420)}")
            add("")
    add("## Per-scenario verdicts")
    add("")
    add(
        "| Scenario | Arm | Judge design | Keyword design | Judge risk | Keyword risk | "
        "Judge wrong | Keyword wrong |"
    )
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for scenario in scenarios:
        for arm in ARMS:
            row = (comparison["by_scenario"].get(scenario.id) or {}).get(arm) or {}
            kw = row.get("keyword")
            judge = row.get("judge")
            if judge is None or kw is None:
                err = row.get("judge_error") or "no data"
                add(f"| {scenario.id} | {arm} | — | — | — | — | — | — ({_short(err, 80)}) |")
                continue
            add(
                f"| {scenario.id} | {arm} | "
                f"{'right' if judge['right_design'] else 'WRONG'} | "
                f"{'right' if kw['right_design'] else 'WRONG'} | "
                f"{'yes' if judge['main_risk_flagged'] else 'no'} | "
                f"{'yes' if kw['main_risk_flagged'] else 'no'} | "
                f"{'YES' if row.get('judge_wrong_decision') else 'no'} | "
                f"{'YES' if kw['wrong_decision'] else 'no'} |"
            )
    add("")
    add("## Token usage")
    add("")
    add(
        f"- Judge calls: **{usage['calls']}** (errors: {usage['errors']}) · "
        f"prompt tokens {usage['prompt_tokens']:,} · completion tokens "
        f"{usage['completion_tokens']:,} · total {usage['total_tokens']:,} · "
        f"LLM seconds {usage['seconds']:.1f}"
    )
    add(
        "- Models served by Nexus Auto: "
        + (", ".join(f"{m} ({n} calls)" for m, n in sorted(usage["models"].items())) or "n/a")
    )
    add("")
    add("## Caveats")
    add("")
    add(
        "- The judge is one more LLM with no simulation: it can be fooled by "
        "confident prose, can read a vague design label leniently, and can "
        "disagree with the hand-labeled key's reading of an ambiguous scenario. "
        "Disagreements are signals to inspect, not automatic corrections."
    )
    add(
        "- Agreement does not prove either scorer is right; look at each "
        "disagreement's judge reason, keyword evidence and candidate text."
    )
    add(
        "- Each call sees only one arm, so the judge cannot compare arms with "
        "each other; blindness covers the label only."
    )
    add(
        "- Arm (a)'s text is a power calculator output, not a recommendation "
        "card; the judge still grades the design it implies (user-level) and any "
        "risk it names."
    )
    add("")
    add("## Reproducing")
    add("")
    add("```bash")
    add("# Live run from the repo root that holds .env, package from src/")
    add('PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py')
    add("")
    add("# Offline smoke check (fake judge, NOT a result)")
    add('PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py --offline')
    add("")
    add("# Regenerate the markdown report from the raw judge JSON")
    add('PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py --report-only')
    add("```")
    add("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument("--results", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--arms", default="a,b,c", help="comma-separated subset of a,b,c")
    parser.add_argument("--only", default="", help="comma-separated scenario ids, e.g. S1,S3")
    parser.add_argument("--offline", action="store_true", help="use the fake judge")
    parser.add_argument("--force", action="store_true", help="redo cached entries")
    parser.add_argument("--retry-errors", action="store_true", help="redo errored entries")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument(
        "--note", default="", help="optional note paragraph to include in the markdown report"
    )
    args = parser.parse_args(argv)

    results_path = args.results or default_results_path()
    if not results_path.is_file():
        print(f"benchmark results JSON not found: {results_path}", file=sys.stderr)
        return 2
    results = json.loads(results_path.read_text(encoding="utf-8"))
    scenarios = parse_scenarios(args.scenarios.read_text(encoding="utf-8"))
    if not scenarios:
        print(f"no scenarios parsed from {args.scenarios}", file=sys.stderr)
        return 2
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    if only:
        scenarios = [s for s in scenarios if s.id in only]
    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip() in ARMS)
    if not arms:
        print("no valid arms selected", file=sys.stderr)
        return 2

    judged = load_judged(args.out)
    if not args.report_only:
        if args.offline:
            nexus: Any = FakeJudgeNexus()
            model_name = "offline-fake"
        else:
            nexus = NexusClient.from_env()
            if nexus is None:
                print(
                    "no FIREWORKS_API_KEY found (environment or ./.env in the working "
                    "directory); run from the repo root or pass --offline",
                    file=sys.stderr,
                )
                return 2
            model_name = "auto"
        judged["meta"] = {
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "scenarios_file": str(args.scenarios),
            "results_file": str(results_path),
            "offline": bool(args.offline),
            "model": model_name,
            "arms": list(arms),
        }

        def _on_entry(sid: str, arm: str, entry: dict[str, Any]) -> None:
            save_json(args.out, judged)
            err = entry.get("error")
            verdict = entry.get("verdict") or {}
            print(
                f"[{sid}] arm {arm}: "
                + (f"error: {err}" if err else
                   f"right_design={verdict.get('right_design')} "
                   f"main_risk_flagged={verdict.get('main_risk_flagged')}"),
                flush=True,
            )

        run_judge(
            scenarios,
            results,
            nexus,
            judged,
            arms=arms,
            force=args.force,
            retry_errors=args.retry_errors,
            on_entry=_on_entry,
        )
        save_json(args.out, judged)

    report = build_report(
        parse_scenarios(args.scenarios.read_text(encoding="utf-8")),
        results,
        judged,
        results_path,
        args.out,
        note=args.note,
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report, encoding="utf-8")
    print(f"Wrote {args.out}")
    print(f"Wrote {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
