"""Live end-to-end smoke test of the integrated pipeline on S1 and S5.

Mirrors the app's results-page flow with live Nexus Auto calls: scripted
intake -> plan -> simulation + sweeps + block sweep (200 runs, like the app)
-> recommend -> second-opinion review -> crash-test summary + guardrails ->
plain-language report (EN + ES) and pre-registration -> red team (S1 only).

Run from the repo root so NexusClient.from_env reads ./.env, with the package
resolved from this worktree's src/:
    PYTHONPATH=<worktree>/src .venv/bin/python <worktree>/scripts/live_smoke_harness.py [S1 S5]

Writes a JSON report to $LIVE_OUT (default: system temp dir) and prints a
short summary. Not part of the app; a testing aid only.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pandas as pd

from experiment_flight_sim import RoutingLog, run_simulation
from experiment_flight_sim.intake import (
    RISK_KEYS,
    IntakeSession,
    fallback_question,
    intake_turn,
    to_simulation_spec,
)
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.plan import plan as run_plan
from experiment_flight_sim.recommend import (
    build_guidance,
    recommend,
    review_recommendation,
)
from experiment_flight_sim.redteam import run_red_team, suggest_fix_for_attack
from experiment_flight_sim.redteam_score import BROKE, score_row
from experiment_flight_sim.report import plain_report_markdown
from experiment_flight_sim.results_view import (
    preregistration_markdown,
    redteam_headline,
    redteam_table_html,
)
from experiment_flight_sim.summary import crash_test_summary, guardrails
from experiment_flight_sim.sweeps import sweep_block_days, sweep_cells, sweep_summary

OUT_DIR = Path(os.environ.get("LIVE_OUT", Path(tempfile.gettempdir()) / "live_smoke"))
N_RUNS = 200
SEED = 42
INTRO = (
    "Hi! Tell me about the experiment you're thinking of running — what change "
    "are you considering, and on what metric? I'll ask a few follow-ups, then "
    "crash-test designs against simulated failure modes."
)

S1_PROMPT = (
    "We run food delivery in 20 cities with about 50,000 weekly customers. We "
    "want to test lowering the delivery fee to see if people order more. "
    "Customers order about 0.8 times a week. We'd be happy with a 3% lift. We "
    "have 4 weeks."
)
S1_FOLLOWUP = (
    "Couriers are shared within a city. And we could turn it on per customer if "
    "we wanted."
)
S5_PROMPT = (
    "We sell project-management software to 1,200 companies with about 15,000 "
    "users in total. We want to test a new onboarding flow to increase weekly "
    "active usage. Users in the same company collaborate a lot. Users are "
    "active about 3 days a week. Looking for a 4% lift in 4 weeks."
)
S5_FOLLOWUP = (
    "The change has to be turned on for a whole company account at a time. "
    "There are 1,200 companies and about 15,000 users, 12 users per company."
)

SCENARIOS: dict[str, dict[str, Any]] = {
    "S1": {
        "label": "S1 delivery fee (shared drivers)",
        "script": [S1_PROMPT, S1_FOLLOWUP],
        "expected_design": "switchback",
        "run_red_team": True,
    },
    "S5": {
        "label": "S5 B2B SaaS upgrades (company accounts)",
        "script": [S5_PROMPT, S5_FOLLOWUP],
        "expected_design": "geo",
        "run_red_team": False,
    },
}

# Answers used only if the intake asks something the script did not cover.
FIELD_ANSWERS: dict[str, str] = {
    "baseline": "About 0.8 orders per customer per week.",
    "minimum_effect_pct": "A 3% lift is worth detecting.",
    "duration_days": "Four weeks, 28 days.",
    "n_users": "About 50,000 customers in 20 cities, 2,500 per city.",
    "n_groups": "20 cities.",
    "group_size": "About 2,500 customers per city.",
    "group_label": "city",
    "target_level": "We could turn it on per customer.",
    "interference": "Couriers are shared within a city.",
    "metric": "Orders per customer.",
    "metric_unit": "orders per customer per week",
    "business_type": "Food delivery marketplace.",
    "change": "Lower the delivery fee.",
}


def _run_intake(
    nexus: Any, log: RoutingLog, script: list[str]
) -> tuple[IntakeSession, list[dict[str, str]], list[dict[str, Any]]]:
    """Drive the intake chat with a scripted user, mirroring app_ui's loop."""
    chat: list[dict[str, str]] = [{"role": "assistant", "content": INTRO}]
    session = IntakeSession()
    transcript: list[dict[str, Any]] = []
    script = list(script)
    for _turn in range(8):
        if script:
            user_msg = script.pop(0)
        elif session.pending():
            user_msg = FIELD_ANSWERS.get(
                session.pending()[0], "Please use the most sensible default."
            )
        else:
            user_msg = "Only at the end — we won't look before day 28. That's everything."
        chat.append({"role": "user", "content": user_msg})
        result = intake_turn(nexus, chat, session, log=log)
        session.update(result)
        reply = result["reply"].strip()
        if session.complete():
            reply = reply or "I have everything I need — confirm the setup below."
        else:
            reply = reply or fallback_question(session.pending()[0])
            if result["ready"]:
                reply += f" One more thing: {fallback_question(session.pending()[0])}"
        chat.append({"role": "assistant", "content": reply})
        transcript.append(
            {
                "user": user_msg,
                "reply": reply,
                "ready": result["ready"],
                "complete": session.complete(),
                "pending": session.pending(),
                "conflicts": session.conflicts,
            }
        )
        if session.complete() and not session.conflicts and session.ready and "?" not in reply:
            break
    return session, chat, transcript


def _confirmed(session: IntakeSession) -> dict[str, Any]:
    """The confirm-card dict app_ui builds from the intake session."""
    values = session.values()
    return {
        "business_type": str(values["business_type"]).strip(),
        "change": str(values["change"]),
        "metric": str(values["metric"]).strip(),
        "metric_unit": str(values["metric_unit"]).strip(),
        "metric_type": str(values.get("metric_type") or "count"),
        "baseline": float(values["baseline"]),
        "baseline_period": str(values["baseline_period"]),
        "minimum_effect_pct": float(values["minimum_effect_pct"]),
        "interference": list(values["interference"]),
        "interference_note": str(values.get("interference_note") or ""),
        "target_level": str(values["target_level"]),
        "n_users": int(values["n_users"]),
        "n_groups": int(values["n_groups"]),
        "group_size": int(values["group_size"]),
        "group_label": str(values.get("group_label") or "").strip(),
        "duration_days": int(values["duration_days"]),
    }


def _logs_to_json(logs: dict[str, RoutingLog]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    totals = {"steps": 0, "seconds": 0.0, "total_tokens": 0}
    for name, log in logs.items():
        for record in log.records:
            rows.append(
                {
                    "log": name,
                    "step": record.step,
                    "model": record.model,
                    "seconds": round(record.seconds, 2),
                    "prompt_tokens": record.prompt_tokens,
                    "completion_tokens": record.completion_tokens,
                    "total_tokens": record.total_tokens,
                    "status": record.status,
                    "error": record.error,
                }
            )
        t = log.totals()
        totals["steps"] += t["steps"]
        totals["seconds"] += t["seconds"]
        totals["total_tokens"] += t["total_tokens"]
    totals["seconds"] = round(totals["seconds"], 2)
    return {"rows": rows, "totals": totals}


def run_scenario(key: str, nexus: Any) -> dict[str, Any]:
    cfg = SCENARIOS[key]
    out: dict[str, Any] = {
        "key": key,
        "label": cfg["label"],
        "expected_design": cfg["expected_design"],
        "errors": [],
    }
    started = time.perf_counter()
    logs: dict[str, RoutingLog] = {}
    intake_log = RoutingLog()
    logs["intake"] = intake_log
    plan_log = RoutingLog()
    logs["plan"] = plan_log
    run_log = RoutingLog()
    logs["simulate"] = run_log
    recommend_log = RoutingLog()
    logs["recommend"] = recommend_log
    redteam_log = RoutingLog()
    logs["redteam"] = redteam_log

    try:
        session, _chat, transcript = _run_intake(nexus, intake_log, cfg["script"])
        out["intake"] = {
            "complete": session.complete(),
            "ready": session.ready,
            "pending": session.pending(),
            "conflicts": session.conflicts,
            "risk_ratings": {
                k: session.risk_rating(k) for k in RISK_KEYS
            },
            "transcript": transcript,
        }
        if not session.complete():
            out["errors"].append(f"intake incomplete: pending {session.pending()}")
            out["timings_s"] = round(time.perf_counter() - started, 1)
            out["logs"] = _logs_to_json(logs)
            return out
        confirmed = _confirmed(session)
        out["intake"]["confirmed"] = confirmed
        spec = to_simulation_spec(confirmed)

        plan_result = run_plan(confirmed, nexus=nexus, log=plan_log)
        out["plan"] = {
            "designs": list(plan_result.designs),
            "failures": list(plan_result.failures),
            "preferred_design": plan_result.preferred_design,
            "sweeps": list(plan_result.sweeps),
            "notes": list(plan_result.notes),
            "rationale": plan_result.rationale,
            "source": plan_result.source,
            "fallback_reason": plan_result.fallback_reason,
        }
        designs = list(plan_result.designs)
        failures = list(plan_result.failures)
        if not designs:
            out["errors"].append("no runnable design")
            out["timings_s"] = round(time.perf_counter() - started, 1)
            out["logs"] = _logs_to_json(logs)
            return out

        with run_log.step("Simulate", model="local Python"):
            results = run_simulation(spec, designs, failures, n_runs=N_RUNS, seed=SEED)
        sweeps = pd.DataFrame()
        if plan_result.sweeps:
            with run_log.step("Sweep", model="local Python"):
                sweeps = sweep_cells(
                    spec, designs, failures, n_runs=N_RUNS, seed=SEED, grid_results=results
                )
        block_table = pd.DataFrame()
        best_block = None
        block_note = None
        if "switchback" in designs:
            with run_log.step("Block sweep", model="local Python"):
                block_table, best_block, block_note = sweep_block_days(
                    spec, n_runs=N_RUNS, seed=SEED, grid_results=results
                )
        out["simulation"] = {
            "cells": len(results),
            "sweep_rows": len(sweeps),
            "block_table": block_table.to_dict("records"),
            "recommended_block_days": best_block,
            "block_note": block_note,
        }
        block_sweep_context = (
            {
                "description": (
                    "Switchback carryover bias at each tested block length; "
                    "block_days is the length of one block in days."
                ),
                "table": block_table.to_dict("records"),
                "recommended_block_days": best_block,
                "note": block_note,
            }
            if not block_table.empty
            else None
        )
        recommend_context = {
            **confirmed,
            "plan_notes": list(plan_result.notes),
            "plan_rationale": plan_result.rationale,
            "block_sweep": block_sweep_context,
        }
        sweep_rows = sweep_summary(sweeps) if not sweeps.empty else None

        # Crash-test verdicts and intake risk ratings feed the Recommend step,
        # exactly as app_ui.py does (small-volume rules: never a design that
        # breaks at the smallest amount of a likely problem; power decides
        # when everything is too small to detect).
        risk_ratings = {k: session.risk_rating(k) for k in RISK_KEYS}
        crash = crash_test_summary(
            results,
            sweeps,
            N_RUNS,
            best_block_days=best_block,
            block_sweep=block_table if not block_table.empty else None,
            group_label=str(confirmed.get("group_label") or ""),
            risk_ratings=risk_ratings,
        )
        guidance = build_guidance(
            results,
            crash=crash,
            risk_ratings=risk_ratings,
            spec=spec,
            context=recommend_context,
            sweeps=sweeps,
        )

        recommendation = recommend(
            spec,
            designs,
            failures,
            results,
            nexus=nexus,
            log=recommend_log,
            preferred_design=plan_result.preferred_design,
            context=recommend_context,
            sweep_summary=sweep_rows,
            guidance=guidance,
        )
        out["recommendation"] = {
            "design": recommendation.design,
            "title": recommendation.title,
            "why": recommendation.why,
            "do": list(recommendation.do),
            "check": recommendation.check,
            "remaining_risks": list(recommendation.remaining_risks),
            "source": recommendation.source,
            "fallback_reason": recommendation.fallback_reason,
            "matches_answer_key": recommendation.design == cfg["expected_design"],
        }

        review = None
        if recommendation.source == "model":
            review = review_recommendation(
                recommendation,
                spec,
                designs,
                failures,
                results,
                nexus=nexus,
                log=recommend_log,
                preferred_design=plan_result.preferred_design,
                context=recommend_context,
                sweep_summary=sweep_rows,
                guidance=guidance,
            )
            adopted = review.recommendation or recommendation
            out["review"] = {
                "verdict": review.verdict,
                "source": review.source,
                "issues": list(review.issues),
                "reason": review.reason,
                "card_adopted": review.source == "revised",
                "final_design": adopted.design,
                "final_title": adopted.title,
                "final_why": adopted.why,
                "final_do": list(adopted.do),
                "final_check": adopted.check,
                "final_remaining_risks": list(adopted.remaining_risks),
            }
            recommendation = adopted
        else:
            out["review"] = None

        guards = guardrails(
            spec,
            sweeps,
            N_RUNS,
            design=recommendation.design,
            risk_ratings=risk_ratings,
        )
        out["crash_test"] = crash.to_dict("records")
        out["guardrails"] = guards

        rec_block_days = best_block if recommendation.design == "switchback" else None
        rec_plain = {
            "design": recommendation.design,
            "title": recommendation.title,
            "why": recommendation.why,
            "do": list(recommendation.do),
            "check": recommendation.check,
            "remaining_risks": list(recommendation.remaining_risks),
        }
        out["preregistration"] = preregistration_markdown(
            confirmed, rec_plain, designs, best_block_days=rec_block_days
        )
        out["report_en"] = plain_report_markdown(
            confirmed, rec_plain, crash, guards, designs,
            best_block_days=rec_block_days, lang="en",
        )
        out["report_es"] = plain_report_markdown(
            confirmed, rec_plain, crash, guards, designs,
            best_block_days=rec_block_days, lang="es",
        )

        if cfg["run_red_team"]:
            report = run_red_team(
                spec,
                recommendation.design,
                designs,
                results,
                nexus=nexus,
                log=redteam_log,
                plan_context={
                    "rationale": plan_result.rationale,
                    "notes": list(plan_result.notes),
                },
            )
            baseline = report.baseline_for(recommendation.design)
            fix_rows: list[dict[str, Any]] = []
            for attack in report.attacks:
                if attack.status != "valid":
                    continue
                row = next(
                    (r for r in attack.rows if r.get("design") == recommendation.design),
                    None,
                )
                if row is None:
                    continue
                verdict = score_row(row, baseline)
                if verdict["verdict"] == BROKE:
                    fix_rows.append(
                        {
                            "title": attack.idea.title,
                            "verdict": verdict["verdict"],
                            "reason": verdict["reason"],
                            "fix": suggest_fix_for_attack(
                                report,
                                attack,
                                confirmed.get("group_label", ""),
                                crash_table=crash,
                                risk_ratings=risk_ratings,
                            ),
                        }
                    )
            table_html = redteam_table_html(
                report,
                confirmed.get("group_label", ""),
                crash_table=crash,
                risk_ratings=risk_ratings,
            )
            out["red_team"] = {
                "status": report.status,
                "reason": report.reason,
                "headline": (
                    redteam_headline(
                        report,
                        group_label=confirmed.get("group_label", ""),
                        crash_table=crash,
                        risk_ratings=risk_ratings,
                    )
                    if report.status == "ok"
                    else None
                ),
                "attacks": [
                    {
                        "title": a.idea.title,
                        "status": a.status,
                        "attempts": a.attempts,
                        "error": a.error,
                    }
                    for a in report.attacks
                ],
                "broke_fixes": fix_rows,
                "table_html": table_html,
                "rejected_ideas": list(report.rejected_ideas),
                "skipped_designs": list(report.skipped_designs),
            }
    except Exception as exc:  # noqa: BLE001 - report the failure, keep going
        out["errors"].append(f"{type(exc).__name__}: {exc}")
    out["timings_s"] = round(time.perf_counter() - started, 1)
    out["logs"] = _logs_to_json(logs)
    return out


def _summary_line(result: dict[str, Any]) -> str:
    rec = result.get("recommendation") or {}
    review = result.get("review") or {}
    logs = result.get("logs", {}).get("totals", {})
    parts = [
        f"{result['key']}: errors={result['errors']}",
        f"design={rec.get('design')} (expected {result['expected_design']})",
        f"review={review.get('verdict')}/{review.get('source')}",
        f"steps={logs.get('steps')} seconds={logs.get('seconds')} "
        f"tokens={logs.get('total_tokens')}",
    ]
    return " | ".join(parts)


def main() -> int:
    keys = [arg for arg in sys.argv[1:] if arg in SCENARIOS] or ["S1", "S5"]
    nexus = NexusClient.from_env()
    if nexus is None:
        print("No FIREWORKS_API_KEY found (run from the repo root with .env).")
        return 2
    import experiment_flight_sim

    print(f"package: {experiment_flight_sim.__file__}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"scenarios": {}}
    for key in keys:
        result = run_scenario(key, nexus)
        report["scenarios"][key] = result
        print(_summary_line(result), flush=True)
        (OUT_DIR / f"{key}.json").write_text(json.dumps(result, indent=2, default=str))
        (OUT_DIR / "report.json").write_text(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
