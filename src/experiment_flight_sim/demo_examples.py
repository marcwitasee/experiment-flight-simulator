"""Pre-computed demo examples loaded from the landing page.

Each example is a JSON snapshot in ``<repo>/examples/`` produced by
``scripts/build_demo_examples.py`` from one full live run of the app pipeline
(intake → plan → simulation + sweeps → recommend + review → red team). Loading
a snapshot restores the complete results page with no model or simulation
calls, so it is instant and behaves the same on the Streamlit Community Cloud
deployment.

The snapshots are plain data files in the repo (not generated at runtime) and
are small enough for the Cloud box; missing files are skipped so the landing
page never breaks if a snapshot is absent.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from experiment_flight_sim.intake import IntakeSession
from experiment_flight_sim.plan import Plan
from experiment_flight_sim.recommend import Recommendation, ReviewResult
from experiment_flight_sim.redteam import AttackIdea, AttackResult, RedTeamReport
from experiment_flight_sim.routing import RoutingLog

# ``src/experiment_flight_sim/demo_examples.py`` -> repo root.
ROOT = Path(__file__).resolve().parents[2]


def _default_examples_dir() -> Path:
    """Repo ``examples/`` dir, falling back to the working directory.

    On Streamlit Community Cloud the app runs from the repo root; the cwd
    fallback keeps the snapshots reachable even if the package is imported
    from an installed copy rather than the source tree.
    """
    for candidate in (ROOT / "examples", Path.cwd() / "examples"):
        if candidate.is_dir():
            return candidate
    return ROOT / "examples"


EXAMPLES_DIR = _default_examples_dir()

# Display order on the landing page. ``file`` is relative to EXAMPLES_DIR.
EXAMPLES: tuple[dict[str, str], ...] = (
    {
        "id": "delivery_fee",
        "scenario": "S1",
        "file": "s1-delivery-fee.json",
        "label": "Delivery fee · 20 cities",
        "blurb": "Shared drivers → take turns by city (switchback)",
    },
    {
        "id": "saas_upgrades",
        "scenario": "S5",
        "file": "s5-saas-accounts.json",
        "label": "B2B SaaS upgrades · 1,200 companies",
        "blurb": "Shared seats → split whole companies (cluster test)",
    },
)


def available_examples() -> list[dict[str, str]]:
    """Examples whose snapshot file exists on disk, in display order."""
    found: list[dict[str, str]] = []
    for example in EXAMPLES:
        path = EXAMPLES_DIR / example["file"]
        if path.is_file():
            found.append({**example, "path": str(path)})
    return found


def _log_from_records(records: list[dict[str, Any]] | None) -> RoutingLog:
    """Rebuild a RoutingLog from the JSON step records."""
    log = RoutingLog()
    for row in records or []:
        record = log.record(
            str(row.get("step") or ""),
            str(row.get("model") or ""),
            float(row.get("seconds") or 0.0),
            status=str(row.get("status") or "ok"),
        )
        record.prompt_tokens = row.get("prompt_tokens")
        record.completion_tokens = row.get("completion_tokens")
        record.total_tokens = row.get("total_tokens")
        record.error = row.get("error")
    return log


def _recommendation_from_dict(data: dict[str, Any] | None) -> Recommendation | None:
    if not data:
        return None
    return Recommendation(
        design=str(data.get("design") or ""),
        title=str(data.get("title") or ""),
        why=str(data.get("why") or ""),
        do=list(data.get("do") or []),
        check=str(data.get("check") or ""),
        remaining_risks=list(data.get("remaining_risks") or []),
        source=str(data.get("source") or "model"),
        fallback_reason=data.get("fallback_reason"),
        too_small=bool(data.get("too_small", False)),
    )


def _review_from_dict(data: dict[str, Any] | None) -> ReviewResult | None:
    if not data:
        return None
    return ReviewResult(
        verdict=str(data.get("verdict") or "unavailable"),
        issues=list(data.get("issues") or []),
        recommendation=_recommendation_from_dict(data.get("recommendation")),
        source=str(data.get("source") or "unavailable"),
        reason=data.get("reason"),
        disagreement=data.get("disagreement"),
    )


def _redteam_from_dict(data: dict[str, Any] | None) -> RedTeamReport | None:
    if not data:
        return None
    ideas = [AttackIdea(**idea) for idea in data.get("ideas") or []]
    attacks: list[AttackResult] = []
    for attack in data.get("attacks") or []:
        attacks.append(
            AttackResult(
                idea=AttackIdea(**attack["idea"]),
                status=str(attack.get("status") or "valid"),
                source=attack.get("source"),
                attempts=int(attack.get("attempts") or 0),
                checks=dict(attack.get("checks") or {}),
                error=attack.get("error"),
                rows=list(attack.get("rows") or []),
            )
        )
    return RedTeamReport(
        status=str(data.get("status") or "ok"),
        recommended_design=data.get("recommended_design"),
        designs=list(data.get("designs") or []),
        ideas=ideas,
        attacks=attacks,
        rejected_ideas=list(data.get("rejected_ideas") or []),
        skipped_designs=list(data.get("skipped_designs") or []),
        reason=data.get("reason"),
        n_runs=int(data.get("n_runs") or 0),
        seed=int(data.get("seed") or 42),
        source=str(data.get("source") or "model"),
        baseline_rows=list(data.get("baseline_rows") or []),
        timings=dict(data.get("timings") or {}),
    )


def _frame(records: list[dict[str, Any]] | None) -> pd.DataFrame:
    """Records to a DataFrame; an empty list stays an empty DataFrame."""
    return pd.DataFrame(records) if records else pd.DataFrame()


def load_example(example_id: str) -> dict[str, Any]:
    """Load one example snapshot and rebuild the app's state objects.

    Returns a dict with the session-state values the results stage reads
    (``chat``, ``intake``, ``spec``, ``intake_context``, ``plan``,
    ``recommendation``, ``review``, the routing logs, red team report) plus
    the simulation frames under ``results``, ``sweeps``, ``block_sweep``,
    ``best_block`` and ``block_note``, and run ``meta``.
    """
    example = next((item for item in EXAMPLES if item["id"] == example_id), None)
    if example is None:
        raise KeyError(f"unknown example: {example_id!r}")
    path = EXAMPLES_DIR / example["file"]
    if not path.is_file():
        raise FileNotFoundError(f"example snapshot not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))

    intake_data = raw.get("intake") or {}
    intake = IntakeSession(
        extracted=dict(intake_data.get("extracted") or {}),
        declined=list(intake_data.get("declined") or []),
        conflicts=list(intake_data.get("conflicts") or []),
        risk_ratings=dict(intake_data.get("risk_ratings") or {}),
        ready=True,
    )
    logs = raw.get("logs") or {}
    plan_data = raw.get("plan") or {}
    plan = Plan(
        designs=list(plan_data.get("designs") or []),
        failures=list(plan_data.get("failures") or []),
        preferred_design=plan_data.get("preferred_design"),
        sweeps=list(plan_data.get("sweeps") or []),
        rationale=dict(plan_data.get("rationale") or {}),
        notes=list(plan_data.get("notes") or []),
        source=str(plan_data.get("source") or "model"),
        fallback_reason=plan_data.get("fallback_reason"),
    )

    return {
        "meta": dict(raw.get("meta") or {}),
        "chat": list(raw.get("chat") or []),
        "intake": intake,
        "intake_log": _log_from_records(logs.get("intake")),
        "intake_context": dict(raw.get("confirmed") or {}),
        "spec": dict(raw.get("spec") or {}),
        "plan": plan,
        "plan_log": _log_from_records(logs.get("plan")),
        "run_log": _log_from_records(logs.get("run")),
        "recommendation": _recommendation_from_dict(raw.get("recommendation")),
        "recommend_log": _log_from_records(logs.get("recommend")),
        "review": _review_from_dict(raw.get("review")),
        "redteam_report": _redteam_from_dict(raw.get("redteam")),
        "redteam_log": _log_from_records(logs.get("redteam")),
        "results": _frame(raw.get("results")),
        "sweeps": _frame(raw.get("sweeps")),
        "block_sweep": _frame(raw.get("block_sweep")),
        "best_block": raw.get("best_block"),
        "block_note": raw.get("block_note"),
    }


__all__ = ["EXAMPLES", "EXAMPLES_DIR", "available_examples", "load_example"]
