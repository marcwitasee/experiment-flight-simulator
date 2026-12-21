"""Build the pre-computed demo example snapshots (S1 and S5).

Runs the app's real pipeline locally with live Nexus Auto calls — scripted
intake chat, Plan, Monte Carlo simulation + failure-intensity sweeps + block
sweep, Recommend, second-opinion Review, and the red team — and writes the
genuine results to compact JSON files in ``examples/``. The app loads these
from the landing page (see ``experiment_flight_sim.demo_examples``), so the
example buttons open the full results page instantly with no model or
simulation calls, on Streamlit Community Cloud as well as locally.

Usage (from the repo root, with .env holding FIREWORKS_API_KEY):

    PYTHONPATH=src .venv/bin/python scripts/build_demo_examples.py
    PYTHONPATH=src .venv/bin/python scripts/build_demo_examples.py --only S1

The snapshot is a real run, not a mock: the routing log shows the real served
models, seconds and tokens, and the card/review/red-team text is what the
models actually returned. If Recommend falls back on a card-rule check it is
retried once (same as the app's retry) so the example shows the model card;
``meta.recommend_attempts`` records how many tries it took.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", ROOT / "scripts"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import benchmark_baseline as bb  # noqa: E402
import pandas as pd  # noqa: E402

from experiment_flight_sim import RoutingLog, run_simulation  # noqa: E402
from experiment_flight_sim.demo_examples import EXAMPLES, EXAMPLES_DIR  # noqa: E402
from experiment_flight_sim.intake import (  # noqa: E402
    FIELD_NAMES,
    RISK_KEYS,
    IntakeSession,
    fallback_question,
    intake_turn,
    to_simulation_spec,
)
from experiment_flight_sim.nexus import NexusClient  # noqa: E402
from experiment_flight_sim.plan import plan as run_plan  # noqa: E402
from experiment_flight_sim.recommend import (  # noqa: E402
    build_guidance,
    recommend,
    review_recommendation,
)
from experiment_flight_sim.redteam import run_red_team  # noqa: E402
from experiment_flight_sim.summary import crash_test_summary  # noqa: E402
from experiment_flight_sim.sweeps import (  # noqa: E402
    sweep_block_days,
    sweep_cells,
    sweep_summary,
)

DEFAULT_N_RUNS = 200
DEFAULT_SEED = 42
MAX_INTAKE_TURNS = bb.MAX_INTAKE_TURNS

# The demo script's own S1 user answer: the fee can be turned on per customer,
# so the split-people (user_level) design is feasible and appears in the crash
# test as the demo script describes. (The benchmark's scripted S1 user says the
# fee can only change city by city, which drops user_level from the plan.)
DEMO_FACT_OVERRIDES: dict[str, dict[str, str]] = {
    "S1": {
        "target_level": "We could turn it on per customer if we wanted.",
    },
}


def _git_info() -> tuple[str | None, str | None]:
    try:
        branch = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()
        commit = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()
        return branch or None, commit or None
    except Exception:  # noqa: BLE001 - metadata is best-effort
        return None, None


def _run_intake(
    scenario: bb.Scenario, nexus: Any
) -> tuple[list[dict[str, str]], IntakeSession, RoutingLog]:
    """The app's chat intake loop with the benchmark's scripted user."""
    intake_log = RoutingLog()
    chat: list[dict[str, str]] = [{"role": "assistant", "content": bb.INTRO}]
    session = IntakeSession()
    given: set[str] = set()
    pending_user = scenario.question

    for turn_index in range(MAX_INTAKE_TURNS):
        chat.append({"role": "user", "content": pending_user})
        result = intake_turn(nexus, chat, session, log=intake_log)
        session.update(result)
        reply = result["reply"].strip()
        complete = session.complete() and not session.conflicts
        if complete:
            reply = reply or "I have everything I need — confirm the setup below."
        else:
            reply = reply or fallback_question(session.pending()[0])
            if result["ready"] and session.pending():
                reply += f" One more thing: {fallback_question(session.pending()[0])}"
        chat.append({"role": "assistant", "content": reply})
        if complete and not bb._asks_followup(result, reply):
            break
        if turn_index == MAX_INTAKE_TURNS - 1:
            break
        if session.conflicts:
            pending_user = bb.conflict_reply(scenario, session.conflicts[0])
        else:
            answer = bb.scripted_user_reply(
                scenario, reply, session.pending(), session.extracted, given
            )
            if not answer:
                if complete:
                    break
                answer = "That's all I know — please use what I've told you."
            pending_user = answer
        for name in FIELD_NAMES:
            if name in session.extracted:
                given.add(name)
        for name in bb._EXTRA_KEYS:
            if name in scenario.facts and any(
                kw in pending_user.lower() for kw in bb.FIELD_KEYWORDS.get(name, ())
            ):
                given.add(name)
    return chat, session, intake_log


def build_example(scenario_id: str, nexus: Any, n_runs: int, seed: int) -> dict[str, Any]:
    scenarios = bb.parse_scenarios(
        (ROOT / "docs" / "benchmark-scenarios.md").read_text(encoding="utf-8")
    )
    scenario = next(s for s in scenarios if s.id == scenario_id)
    overrides = DEMO_FACT_OVERRIDES.get(scenario_id, {})
    scenario.facts.update(overrides)
    example = next(e for e in EXAMPLES if e["scenario"] == scenario_id)
    started = time.perf_counter()

    print(f"[{scenario_id}] intake…", flush=True)
    chat, session, intake_log = _run_intake(scenario, nexus)
    if not (session.complete() and not session.conflicts):
        raise RuntimeError(f"{scenario_id}: intake did not complete: pending={session.pending()}")
    confirmed = bb.build_confirmed(session.values())
    spec = to_simulation_spec(confirmed)

    print(f"[{scenario_id}] plan…", flush=True)
    plan_log = RoutingLog()
    plan_result = run_plan(confirmed, nexus=nexus, log=plan_log)
    designs = list(plan_result.designs)
    failures = list(plan_result.failures)
    if not designs:
        raise RuntimeError(f"{scenario_id}: plan returned no runnable design")
    print(f"[{scenario_id}] plan: {designs} x {failures}", flush=True)

    print(f"[{scenario_id}] simulate ({n_runs} runs/cell)…", flush=True)
    run_log = RoutingLog()
    with run_log.step("Simulate", model="local Python"):
        results = run_simulation(spec, designs, failures, n_runs=n_runs, seed=seed)
    if plan_result.sweeps:
        with run_log.step("Sweep", model="local Python"):
            sweeps = sweep_cells(
                spec, designs, list(plan_result.sweeps), n_runs=n_runs, seed=seed,
                grid_results=results,
            )
    else:
        sweeps = pd.DataFrame()
    block_table = pd.DataFrame()
    best_block = None
    block_note = None
    if "switchback" in designs:
        with run_log.step("Block sweep", model="local Python"):
            block_table, best_block, block_note = sweep_block_days(
                spec, n_runs=n_runs, seed=seed, grid_results=results
            )

    block_sweep_context = (
        {
            "description": (
                "Switchback carryover bias at each tested block length; "
                "block_days is the length of one block in days."
            ),
            "table": bb._records(block_table),
            "recommended_block_days": best_block,
            "note": block_note,
        }
        if not block_table.empty
        else None
    )

    risk_ratings = {key: session.risk_rating(key) for key in RISK_KEYS}
    group_label = str(confirmed.get("group_label") or "")
    crash = crash_test_summary(
        results,
        sweeps,
        n_runs,
        best_block_days=best_block,
        block_sweep=block_table if not block_table.empty else None,
        group_label=group_label,
        risk_ratings=risk_ratings,
    )
    user_messages = [m["content"] for m in chat if m.get("role") == "user"]
    recommend_context = {
        **confirmed,
        "user_text": " ".join(user_messages),
        "plan_notes": list(plan_result.notes),
        "plan_rationale": plan_result.rationale,
        "block_sweep": block_sweep_context,
    }
    sweep_rows = sweep_summary(sweeps) if not sweeps.empty else None
    guidance = build_guidance(
        results, crash=crash, risk_ratings=risk_ratings, spec=spec,
        context=recommend_context, sweeps=sweeps,
    )

    print(f"[{scenario_id}] recommend + review…", flush=True)
    recommend_log = RoutingLog()
    recommendation = None
    review = None
    attempts = 0
    for attempt in range(2):
        attempts = attempt + 1
        attempt_log = RoutingLog()
        rec = recommend(
            spec, designs, failures, results, nexus=nexus, log=attempt_log,
            preferred_design=plan_result.preferred_design,
            context=recommend_context, sweep_summary=sweep_rows, guidance=guidance,
        )
        rev = None
        if rec.source == "model":
            rev = review_recommendation(
                rec, spec, designs, failures, results, nexus=nexus, log=attempt_log,
                preferred_design=plan_result.preferred_design,
                context=recommend_context, sweep_summary=sweep_rows, guidance=guidance,
            )
            rec = rev.recommendation or rec
        recommendation, review, recommend_log = rec, rev, attempt_log
        if rec.source == "model":
            break
        print(
            f"[{scenario_id}] recommend fell back ({rec.fallback_reason}); "
            f"{'retrying' if attempt == 0 else 'keeping fallback'}",
            flush=True,
        )

    print(f"[{scenario_id}] red team…", flush=True)
    redteam_log = RoutingLog()
    redteam_report = run_red_team(
        spec,
        recommendation.design,
        designs,
        results,
        nexus=nexus,
        log=redteam_log,
        plan_context={"rationale": plan_result.rationale, "notes": list(plan_result.notes)},
    )
    print(
        f"[{scenario_id}] red team: status={redteam_report.status}, "
        f"attacks={len(redteam_report.attacks)}",
        flush=True,
    )

    branch, commit = _git_info()
    payload: dict[str, Any] = {
        "meta": {
            "id": example["id"],
            "scenario": scenario_id,
            "question": scenario.question,
            "label": example["label"],
            "blurb": example["blurb"],
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "branch": branch,
            "commit": commit,
            "n_runs": n_runs,
            "seed": seed,
            "recommend_attempts": attempts,
            "fact_overrides": overrides,
            "wall_seconds": round(time.perf_counter() - started, 1),
        },
        "chat": chat,
        "intake": {
            "extracted": session.extracted,
            "declined": list(session.declined),
            "conflicts": list(session.conflicts),
            "risk_ratings": session.risk_ratings,
        },
        "confirmed": confirmed,
        "spec": spec,
        "plan": asdict(plan_result),
        "results": bb._records(results),
        "sweeps": bb._records(sweeps),
        "block_sweep": bb._records(block_table),
        "best_block": best_block,
        "block_note": block_note,
        "recommendation": asdict(recommendation),
        "review": asdict(review) if review is not None else None,
        "redteam": asdict(redteam_report),
        "logs": {
            "intake": [asdict(r) for r in intake_log.records],
            "plan": [asdict(r) for r in plan_log.records],
            "run": [asdict(r) for r in run_log.records],
            "recommend": [asdict(r) for r in recommend_log.records],
            "redteam": [asdict(r) for r in redteam_log.records],
        },
    }
    return bb._json_safe(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", default="", help="comma-separated scenario ids, e.g. S1")
    parser.add_argument("--n-runs", type=int, default=DEFAULT_N_RUNS)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out-dir", type=Path, default=EXAMPLES_DIR)
    args = parser.parse_args(argv)

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    targets = [e for e in EXAMPLES if not only or e["scenario"] in only]
    if not targets:
        print("no matching examples", file=sys.stderr)
        return 2

    nexus = NexusClient.from_env()
    if nexus is None:
        print(
            "no FIREWORKS_API_KEY found (environment or ./.env in the working directory); "
            "run from the repo root or export the key",
            file=sys.stderr,
        )
        return 2

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for example in targets:
        payload = build_example(example["scenario"], nexus, args.n_runs, args.seed)
        out_path = args.out_dir / example["file"]
        out_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"Wrote {out_path} ({out_path.stat().st_size:,} bytes)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
