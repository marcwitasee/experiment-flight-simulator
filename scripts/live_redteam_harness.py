"""Live red-team harness: run run_red_team end to end on five setups.

Run from the repo root so NexusClient.from_env reads ./.env and the package
resolves from src/:
    .venv/bin/python scripts/live_redteam_harness.py [SETUP ...]

With no arguments it runs all five setups twice each (live Nexus Auto calls,
roughly 430k tokens). Name setups to run a subset, e.g. S1_delivery_fee.

Writes raw writer replies and a JSON report into OUT_DIR (set LIVE_OUT to
change it). Not part of the app; a testing and evaluation aid only.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

from experiment_flight_sim import GRID_FAILURES, RoutingLog, run_simulation
from experiment_flight_sim.intake import to_simulation_spec
from experiment_flight_sim.nexus import NexusClient
from experiment_flight_sim.plan import plan as run_plan
from experiment_flight_sim.redteam import run_red_team
from experiment_flight_sim.redteam_score import damage_score, passes

OUT_DIR = Path(
    os.environ.get("LIVE_OUT", Path(tempfile.gettempdir()) / "live_redteam")
)

BASE = {
    "metric_type": "count",
    "interference_note": "",
    "target_level": "location",
}


def _values(**overrides):
    values = {
        "business_type": "unspecified",
        "change": "unspecified",
        "metric": "orders",
        "metric_unit": "per user per week",
        "baseline": 1.0,
        "baseline_period": "week",
        "minimum_effect_pct": 3.0,
        "interference": ["shared_supply"],
        "n_users": 50_000,
        "n_groups": 20,
        "group_size": 2_500,
        "group_label": "city",
        "duration_days": 28,
        **BASE,
    }
    values.update(overrides)
    return values


SETUPS = {
    "S1_delivery_fee": {
        "values": _values(
            business_type="food delivery marketplace",
            change="lower the delivery fee to $0",
            metric="orders per customer",
            baseline=0.8,
            interference=["shared_supply"],
            target_level="location",
            n_users=50_000,
            n_groups=20,
            group_size=2_500,
            group_label="city",
            duration_days=28,
        ),
        "designs": ["user_level", "switchback"],
        "recommended": "switchback",
    },
    "S2_newsletter": {
        "values": _values(
            business_type="online store newsletter",
            change="a new subject line",
            metric="open rate",
            metric_unit="% of sends",
            metric_type="binary",
            baseline=0.20,
            baseline_period="send",
            minimum_effect_pct=5.0,
            interference=["none"],
            target_level="user",
            n_users=40_000,
            n_groups=1,
            group_size=40_000,
            group_label="",
            duration_days=14,
        ),
        "designs": ["user_level", "switchback"],
        "recommended": "user_level",
    },
    "S7_marketplace_peeking": {
        "values": _values(
            business_type="online marketplace",
            change="a new search ranking",
            metric="purchases per buyer",
            baseline=0.5,
            interference=["none"],
            target_level="user",
            n_users=80_000,
            n_groups=1,
            group_size=80_000,
            group_label="",
            duration_days=28,
        ),
        "designs": ["user_level", "switchback"],
        "recommended": "user_level",
    },
    "grocery_12_stores": {
        "values": _values(
            business_type="grocery chain",
            change="a new store layout",
            metric="basket orders per customer",
            baseline=1.0,
            interference=["shared_location"],
            target_level="location",
            n_users=24_000,
            n_groups=12,
            group_size=2_000,
            group_label="store",
            duration_days=28,
        ),
        "designs": ["user_level", "switchback"],
        "recommended": "switchback",
    },
    "S3_ride_hailing": {
        "values": _values(
            business_type="ride-hailing app",
            change="surge-pricing changes",
            metric="trips per rider",
            baseline=2.0,
            interference=["shared_supply"],
            target_level="location",
            n_users=60_000,
            n_groups=15,
            group_size=4_000,
            group_label="city",
            duration_days=21,
            minimum_effect_pct=2.0,
        ),
        "designs": ["user_level", "switchback"],
        "recommended": "switchback",
    },
}


class RecordingNexus:
    """Pass-through to NexusClient that keeps every reply for inspection."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = []

    def complete(self, messages, *, log=None, step="agent", **kwargs):
        started = time.perf_counter()
        try:
            response = self.inner.complete(messages, log=log, step=step, **kwargs)
        except Exception as exc:
            self.calls.append(
                {"step": step, "error": f"{type(exc).__name__}: {exc}",
                 "seconds": round(time.perf_counter() - started, 2)}
            )
            raise
        max_tokens = kwargs.get("max_tokens")
        self.calls.append(
            {
                "step": step,
                "model": response.model,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "finish_reason": response.finish_reason,
                "max_tokens": max_tokens,
                "cut_off": response.finish_reason == "length"
                or (response.completion_tokens or 0) >= (max_tokens or 0),
                "text": response.text,
                "seconds": round(time.perf_counter() - started, 2),
            }
        )
        return response


def _run_setup(name, config, run_index):
    values = config["values"]
    spec = to_simulation_spec(values)
    designs = config["designs"]
    recommended = config["recommended"]
    plan_result = run_plan(values, nexus=None, log=None)
    results = run_simulation(spec, designs, list(GRID_FAILURES), n_runs=20, seed=42)

    client = NexusClient.from_env()
    if client is None:
        raise RuntimeError("no API key found (run from the main checkout)")
    recorder = RecordingNexus(client)
    log = RoutingLog()
    started = time.perf_counter()
    report = run_red_team(
        spec,
        recommended,
        designs,
        results,
        nexus=recorder,
        log=log,
        plan_context={
            "rationale": plan_result.rationale,
            "notes": list(plan_result.notes),
        },
        n_runs=100,
    )
    wall = round(time.perf_counter() - started, 1)

    run_dir = OUT_DIR / f"{name}_run{run_index}"
    run_dir.mkdir(parents=True, exist_ok=True)
    for i, call in enumerate(recorder.calls):
        if "text" in call:
            step_name = call["step"].replace(" ", "_").replace("/", "-")
            (run_dir / f"{i:02d}_{step_name}.txt").write_text(call["text"])

    metrics = report.metrics()
    attacks = []
    for attack in report.attacks:
        slug = attack.idea.slug
        call_keys = (
            "step", "model", "completion_tokens", "finish_reason",
            "max_tokens", "cut_off", "seconds",
        )
        calls = [
            {k: call[k] for k in call_keys if k in call}
            for call in recorder.calls
            if slug in call["step"]
        ]
        per_design = {}
        if not metrics.empty:
            part = metrics[metrics["attack"] == slug]
            for row in part.to_dict("records"):
                per_design[row["design"]] = {
                    "bias_pct": row["bias_pct"],
                    "fpr": row["false_positive_rate"],
                    "coverage": row["ci_coverage"],
                    "runtime_s": row["runtime_s"],
                    "passes": passes(row),
                    "damage": damage_score(row),
                }
        attacks.append(
            {
                "slug": slug,
                "title": attack.idea.title,
                "mechanism": attack.idea.mechanism,
                "status": attack.status,
                "attempts": attack.attempts,
                "error": attack.error,
                "checks": attack.checks,
                "calls": calls,
                "designs": per_design,
            }
        )

    totals = log.totals()
    summary = {
        "setup": name,
        "run": run_index,
        "recommended": recommended,
        "ideas": [idea.slug for idea in report.ideas],
        "rejected_ideas": report.rejected_ideas,
        "attacks": attacks,
        "valid": sum(1 for a in report.attacks if a.status == "valid"),
        "total_attacks": len(report.attacks),
        "calls": len(recorder.calls),
        "tokens": totals["total_tokens"],
        "prompt_tokens": totals["prompt_tokens"],
        "completion_tokens": totals["completion_tokens"],
        "wall_s": wall,
        "log_steps": [
            {"step": r.step, "model": r.model, "seconds": r.seconds,
             "completion_tokens": r.completion_tokens, "status": r.status}
            for r in log.records
        ],
        "status": report.status,
        "reason": report.reason,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main():
    setups = sys.argv[1:] or list(SETUPS)
    all_summaries = []
    for name in setups:
        for run_index in (1, 2):
            print(f"\n=== {name} run {run_index} ===", flush=True)
            summary = _run_setup(name, SETUPS[name], run_index)
            all_summaries.append(summary)
            print(
                f"status={summary['status']} valid={summary['valid']}/{summary['total_attacks']} "
                f"calls={summary['calls']} tokens={summary['tokens']} wall={summary['wall_s']}s",
                flush=True,
            )
            for attack in summary["attacks"]:
                calls = ", ".join(
                    f"{c['step']}[{c.get('model')}, {c.get('completion_tokens')}tok, "
                    f"cut={c.get('cut_off')}, {c.get('seconds')}s]"
                    for c in attack["calls"]
                )
                print(
                    f"  - {attack['slug']}: {attack['status']} "
                    f"attempts={attack['attempts']} {calls}"
                )
                if attack["error"]:
                    print(f"      error: {attack['error'][:160]}")
                for design, m in attack["designs"].items():
                    print(
                        f"      {design}: bias={m['bias_pct']} fpr={m['fpr']} "
                        f"cov={m['coverage']} passes={m['passes']} "
                        f"damage={m['damage']} sim={m['runtime_s']}s"
                    )
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "all_summaries.json").write_text(json.dumps(all_summaries, indent=2))
    print(f"\nWrote {OUT_DIR / 'all_summaries.json'}")


if __name__ == "__main__":
    main()
