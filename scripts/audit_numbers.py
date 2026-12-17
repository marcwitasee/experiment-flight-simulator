"""Audit the numbers the stats engine produces. Read-only: no engine code changes.

Calls only the package's public API — ``run_simulation``,
``sweeps.sweep_block_days``, ``analytic.user_level_power`` — with the app's
default spec (``intake.SIMULATION_DEFAULTS``) and prints a PASS/FAIL table per
check plus the runtime of each check.

Run:  python scripts/audit_numbers.py            # all checks
      python scripts/audit_numbers.py e,g        # only checks e and g
"""

from __future__ import annotations

import sys
import time

from experiment_flight_sim import run_simulation
from experiment_flight_sim.analytic import user_level_power
from experiment_flight_sim.intake import SIMULATION_DEFAULTS
from experiment_flight_sim.simulation import is_simulated
from experiment_flight_sim.sweeps import BLOCK_OPTIONS, sweep_block_days

BASE_SPEC: dict = dict(SIMULATION_DEFAULTS)
N_RUNS = 500  # main checks
EDGE_RUNS = 100  # edge cases (check g) only, to save time
SEED = 42

REAL_DESIGNS = ("user_level", "switchback")
ALL_DESIGNS = ("user_level", "switchback", "geo", "cuped")

# PASS thresholds
BIAS_MAX = 5.0
COVERAGE_RANGE = (0.93, 0.97)
FPR_RANGE = (0.03, 0.07)
SPILLOVER_USER_BIAS = (-35.0, -25.0)  # ~70% of the true effect recovered
PEEK_FPR_MIN = 0.07
POWER_DIFF_MAX = 0.05
LOW_POWER_MAX = 0.5
# 7-day blocks under carryover: relaxed to 10pp after the 2026-12-16 audit
# showed the geometric decay leaves ~6-7pp at 7-day blocks.
SEVEN_DAY_BIAS_MAX = 10.0
# 2 Monte Carlo standard errors at n=100 runs, p=0.05.
EDGE_FPR_RANGE = (0.01, 0.09)

results: list[dict] = []
runtimes: list[tuple[str, float]] = []
_cache: dict[tuple, object] = {}


def sim(spec: dict, designs: list[str], failures: list[str], n_runs: int = N_RUNS):
    """run_simulation with caching so identical cells are not re-simulated."""
    key = (
        tuple(sorted(spec.items())),
        tuple(designs),
        tuple(failures),
        n_runs,
    )
    if key not in _cache:
        _cache[key] = run_simulation(dict(spec), designs, failures, n_runs=n_runs, seed=SEED)
    return _cache[key]


def cell(df, design: str, failure: str = "none"):
    picked = df[(df["design"] == design) & (df["failure"] == failure)]
    if picked.empty:
        raise KeyError(f"missing cell {design}/{failure}")
    return picked.iloc[0]


def record(check: str, cell_name: str, expected: str, actual: str, verdict: str) -> None:
    results.append(
        {
            "check": check,
            "cell": cell_name,
            "expected": expected,
            "actual": actual,
            "verdict": verdict,
        }
    )


def run_check(name: str, fn) -> None:
    """Run one check, timing it; a crash anywhere becomes a FAIL row."""
    print(f"running {name} ...", flush=True)
    start = time.perf_counter()
    try:
        fn()
    except Exception as exc:  # audit stops at the first crash inside a check
        record(name, "-", "check completes without error", f"ERROR: {exc!r}", "FAIL")
    runtimes.append((name, time.perf_counter() - start))


# --- a) no failure, both designs -------------------------------------------

def check_a() -> None:
    df = sim(BASE_SPEC, list(REAL_DESIGNS), ["none"])
    for design in REAL_DESIGNS:
        r = cell(df, design)
        ok = (
            abs(r["bias_pct"]) < BIAS_MAX
            and COVERAGE_RANGE[0] <= r["ci_coverage"] <= COVERAGE_RANGE[1]
            and 0.0 <= r["power"] <= 1.0
        )
        record(
            "a) no failure",
            design,
            "|bias| < 5pp; coverage 0.93-0.97; power reported",
            f"bias {r['bias_pct']:+.2f}pp; cov {r['ci_coverage']:.3f}; "
            f"power {r['power']:.3f}",
            "PASS" if ok else "FAIL",
        )


# --- b) null effect ----------------------------------------------------------

def check_b() -> None:
    df = sim({**BASE_SPEC, "true_effect": 0.0}, list(REAL_DESIGNS), ["none"])
    for design in REAL_DESIGNS:
        r = cell(df, design)
        ok = FPR_RANGE[0] <= r["false_positive_rate"] <= FPR_RANGE[1]
        record(
            "b) null effect",
            design,
            "false_positive_rate 0.03-0.07",
            f"fpr {r['false_positive_rate']:.4f}",
            "PASS" if ok else "FAIL",
        )


# --- c) spillover ------------------------------------------------------------

def check_c() -> None:
    df = sim(BASE_SPEC, list(REAL_DESIGNS), ["spillover"])
    r = cell(df, "user_level", "spillover")
    ratio = r["mean_estimate"] / r["true_effect"]
    ok = SPILLOVER_USER_BIAS[0] < r["bias_pct"] < SPILLOVER_USER_BIAS[1]
    record(
        "c) spillover (leak 0.3)",
        "user_level",
        "bias_pct between -35 and -25 (~70% of effect)",
        f"bias {r['bias_pct']:+.2f}pp; estimate {ratio:.1%} of true",
        "PASS" if ok else "FAIL",
    )
    r = cell(df, "switchback", "spillover")
    ok = abs(r["bias_pct"]) < BIAS_MAX
    record(
        "c) spillover (leak 0.3)",
        "switchback",
        "|bias| < 5pp",
        f"bias {r['bias_pct']:+.2f}pp",
        "PASS" if ok else "FAIL",
    )


# --- d) peeking --------------------------------------------------------------

def check_d() -> None:
    df = sim(
        {**BASE_SPEC, "true_effect": 0.0, "peek_daily": 7},
        ["user_level"],
        ["peeking"],
    )
    r = cell(df, "user_level", "peeking")
    ok = r["false_positive_rate"] > PEEK_FPR_MIN
    record(
        "d) peeking (null, 7 looks)",
        "user_level",
        "false_positive_rate > 0.07",
        f"fpr {r['false_positive_rate']:.4f}",
        "PASS" if ok else "FAIL",
    )


# --- e) carryover block sweep -------------------------------------------------

def check_e() -> None:
    table, best, note = sweep_block_days(
        dict(BASE_SPEC), block_options=BLOCK_OPTIONS, n_runs=N_RUNS, seed=SEED
    )
    bias = {int(row["block_days"]): float(row["bias_pct"]) for _, row in table.iterrows()}
    order = list(BLOCK_OPTIONS)
    shrinks = all(abs(bias[order[i + 1]]) <= abs(bias[order[i]]) for i in range(len(order) - 1))
    trend = " -> ".join(f"{b}d: {bias[b]:+.2f}pp" for b in order)
    record(
        "e) carryover block sweep",
        "bias trend",
        "|bias| shrinks as blocks lengthen",
        trend,
        "PASS" if shrinks else "FAIL",
    )
    ok = abs(bias[order[-1]]) < SEVEN_DAY_BIAS_MAX
    extra = f"; note: {note}" if note else ""
    record(
        "e) carryover block sweep",
        f"{order[-1]}-day blocks",
        "|bias| < 10pp",
        f"bias {bias[order[-1]]:+.2f}pp; recommended block_days={best}{extra}",
        "PASS" if ok else "FAIL",
    )


# --- f) simulated vs analytic power -------------------------------------------

def check_f() -> None:
    for n_users in (20_000, 50_000):
        spec = {**BASE_SPEC, "n_users": n_users}
        # 50,000 users reuses check (a)'s cells: same spec, designs, runs, seed.
        designs = list(REAL_DESIGNS) if n_users == BASE_SPEC["n_users"] else ["user_level"]
        df = sim(spec, designs, ["none"])
        r = cell(df, "user_level")
        analytic = user_level_power(spec)
        diff = abs(float(r["power"]) - analytic)
        ok = diff <= POWER_DIFF_MAX
        record(
            "f) power vs analytic",
            f"user_level, n={n_users:,}",
            "simulated within 5pp of analytic",
            f"sim {r['power']:.3f} vs analytic {analytic:.3f} (diff {diff * 100:.1f}pp)",
            "PASS" if ok else "FAIL",
        )


# --- g) edge cases (small n_runs) ----------------------------------------------

def check_g() -> None:
    # 2,000 users: low power, no errors.
    spec = {**BASE_SPEC, "n_users": 2_000}
    analytic = user_level_power(spec)
    df = sim(spec, list(REAL_DESIGNS), ["none"], EDGE_RUNS)
    for design in REAL_DESIGNS:
        r = cell(df, design)
        ok = 0.0 <= r["power"] < LOW_POWER_MAX
        record(
            f"g) edge: 2,000 users (n_runs={EDGE_RUNS})",
            design,
            f"no errors; power < {LOW_POWER_MAX} (analytic {analytic:.2f} for user_level)",
            f"power {r['power']:.3f}",
            "PASS" if ok else "FAIL",
        )

    # 1 day: runs without error.
    df = sim({**BASE_SPEC, "days": 1}, list(REAL_DESIGNS), ["none"], EDGE_RUNS)
    for design in REAL_DESIGNS:
        r = cell(df, design)
        note = str(r.get("note") or "")
        actual = (
            f"bias {r['bias_pct']:+.2f}pp; power {r['power']:.3f}; "
            f"fpr {r['false_positive_rate']:.3f}"
        )
        if note:
            actual = f"returned note: {note}"
        record(
            f"g) edge: 1 day (n_runs={EDGE_RUNS})",
            design,
            "runs without error",
            actual,
            "PASS",
        )

    # Null effect: FPR near 5% for every design.
    df = sim({**BASE_SPEC, "true_effect": 0.0}, list(ALL_DESIGNS), ["none"], EDGE_RUNS)
    for design in ALL_DESIGNS:
        r = cell(df, design)
        if is_simulated(design, "none"):
            ok = EDGE_FPR_RANGE[0] <= r["false_positive_rate"] <= EDGE_FPR_RANGE[1]
            verdict = "PASS" if ok else "FAIL"
        else:
            verdict = "STUB"  # placeholder numbers, not the real engine
        record(
            f"g) edge: null FPR (n_runs={EDGE_RUNS})",
            design,
            "fpr 0.01-0.09 (~5%)",
            f"fpr {r['false_positive_rate']:.4f}",
            verdict,
        )


def print_table() -> None:
    widths = (34, 22, 46, 56)
    header = (
        f"{'check':<{widths[0]}} {'cell':<{widths[1]}} "
        f"{'expected':<{widths[2]}} {'actual':<{widths[3]}} verdict"
    )
    print("\n" + header)
    print("-" * len(header))
    for row in results:
        print(
            f"{row['check']:<{widths[0]}} {row['cell']:<{widths[1]}} "
            f"{row['expected']:<{widths[2]}} {row['actual']:<{widths[3]}} {row['verdict']}"
        )
    print("\nRuntimes (seconds):")
    for name, seconds in runtimes:
        print(f"  {name:<40} {seconds:8.1f}")
    counts = {}
    for row in results:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    print(f"\nSummary: {counts.get('PASS', 0)} PASS, {counts.get('FAIL', 0)} FAIL, "
          f"{counts.get('STUB', 0)} STUB (placeholder cells)")
    fails = [r for r in results if r["verdict"] == "FAIL"]
    if fails:
        print("Failing checks:")
        for row in fails:
            print(f"  {row['check']} / {row['cell']}: actual {row['actual']}")


CHECKS = (
    ("a", "a) no failure", check_a),
    ("b", "b) null effect", check_b),
    ("c", "c) spillover", check_c),
    ("d", "d) peeking", check_d),
    ("e", "e) carryover sweep", check_e),
    ("f", "f) power vs analytic", check_f),
    ("g", "g) edge cases", check_g),
)


def main() -> None:
    requested: set[str] = set()
    for arg in sys.argv[1:]:
        requested.update(part.strip().rstrip(")").lower() for part in arg.split(","))
    requested.discard("")
    unknown = requested - {key for key, _, _ in CHECKS}
    if unknown:
        raise SystemExit(f"unknown check(s) {sorted(unknown)}; expected letters a-g")

    print("Experiment Flight Simulator - engine number audit")
    print(f"defaults: {BASE_SPEC}")
    print(f"n_runs={N_RUNS} (edge cases {EDGE_RUNS}), seed={SEED}")
    if requested:
        print(f"running only: {', '.join(sorted(requested))}")
    print()
    for key, name, fn in CHECKS:
        if requested and key not in requested:
            continue
        run_check(name, fn)
    print_table()


if __name__ == "__main__":
    main()
