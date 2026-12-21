# Preflight Lab

[![CI](https://github.com/marcwitasee/experiment-flight-simulator/actions/workflows/ci.yml/badge.svg)](https://github.com/marcwitasee/experiment-flight-simulator/actions/workflows/ci.yml)

A flight simulator for experiments: your users aren't independent, but standard
power calculators assume they are. We show when that interference breaks your
A/B test and which design survives, before you spend weeks of traffic on it.

Built for the **Fireworks Ultra-fast Buildathon** (Indie track). Build window
Dec 14–20, 2026; submission due Dec 21, 1:59 AM Mexico City time.

## Problem

Standard power calculators assume users are independent. Often they aren't:
shared couriers in a delivery marketplace, teammates sharing SaaS seats, geo
campaigns, limited stock or capacity. When treated users affect control users,
a clean-looking A/B test returns the wrong answer after weeks of traffic. Small
and mid-size teams without experimentation staff have no cheap way to find
that out before committing.

## What it does

The app opens on a landing page: a gradient hero ("Test your experiment plan
before you run it."), a crash-test grid illustration, four "How it works"
cards (01 Describe, 02 Simulate, 03 Recommend, 04 Red team), and a primary
**Start crash-testing your experiment** button ("Free to try · takes about 2
minutes"). Below it, **pre-computed example** buttons (S1 delivery fee, S5 B2B
SaaS upgrades) open the full results page instantly from saved real runs in
`examples/` — no model or simulation calls, so they work the same on the
Cloud deployment (regenerate with `scripts/build_demo_examples.py`). Clicking
Start opens the chat intake below the hero; a 5-step progress bar (Understand,
Plan, Simulate, Recommend, Red team) highlights the step running now. "New
experiment" returns to the landing page; "Edit setup" returns to the chat.

Given a plain-English experiment question, the app:

1. **Intake** — a chat collects facts about the business and the test (change,
   metric, unit, baseline and period, smallest lift, duration, what users share
   that lets them affect each other, the finest level the change can be
   assigned at, the counts at those levels, and whether they have past data on
   the same users — needed to offer CUPED), keeps asking until the required
   facts are filled or declined (then falls back to labelled defaults), and
   confirms the setup before anything runs. It never asks the user to choose a
   design and never recommends one.
2. **Plan** — a model picks candidate designs and failure modes from the
   validated library, with a reason for each failure mode included or left out
   (it can include `srm` when some treated users cannot get the change). Plain
   code validates feasibility, keeps the no-failure reference, and falls back
   to deterministic facts-to-design rules if the model call fails. Plan sets no
   failure intensities and no block length.
3. **Simulate** — 200 runs per design × failure cell by default (the app's
   interactive setting; validation and contract tests run at 500). Cells run in
   parallel processes, seeded per cell so results match the sequential loop
   exactly. Every planned failure mode is swept over its fixed intensity range
   (spillover 5–50% leak, peeking 2–28 looks, carryover 25–75%), reusing the
   grid rows for the default-intensity points instead of re-simulating them.
   When switchback is planned, block lengths 1, 2, 3 and 7 days are swept too.
4. **Recommend** — a structured plain-language card at the top of the results
   page (title, one-sentence why with the key number in bold, Do bullets, Check
   line) plus the remaining risks. The agent pushes back when the
   standard-practice design fails; it gets the plan rationale, the sweep
   summary and the block-length sweep, and follows the step rules in
   [docs/benchmark-scenarios.md](docs/benchmark-scenarios.md). A
   **second-opinion reviewer** then checks the card against the same rules
   (R0–R13) in one more Nexus call and may revise its wording only (the
   revised card must pass the same validation and jargon check; if it
   proposes a different design, the original card stays and a disagreement
   note shows). A grey line under the card reads "🔎 Checked by a second
   model."; the revised/kept detail stays in the routing log's `Review` row.

The results page runs top to bottom as **Our recommendation** → **Crash
test** → **Show the math** → **Red team: we tried to break this
recommendation** → **Downloads**, each with its own header and dividers, and
content-width buttons. **Crash test** shows a collapsed expander ("Show the
✅/⚠️/❌ grid for every design × what could go wrong") holding a break-even
grid (one row per design, one column per problem — nothing goes wrong / people
influence each other / the effect lingers) with ✅ / ⚠️ / ❌ cells in plain
words ("Works", "Never breaks", "Breaks past 20%", "Breaks at the smallest
amount", "Doesn't apply", "Likely low risk for you") and a fix in breaking
cells. Column subtitles carry
the intake's per-risk likelihood for this user, guardrail cards cover peeking
("stopping early when it looks good") and sample ratio mismatch (wording
follows the intake risk rating), and a three-card legend explains the colours.
**Show the math** is a collapsed expander ("Raw numbers, sweeps, simulation
settings, full routing log") holding the plan rationale and notes, the
settings, the raw results as a grouped bar chart with a **Metric** dropdown
(table in a collapsed "Show table details" expander), the failure-intensity
sweeps as line charts with a "Show false-positive rate too" toggle (tables in
"Show table details"), the switchback block-length chart with a
**Recommended** marker (table in "Show table details"), and the routing log
(which model ran each agent step) with its totals. The **Red team** section
holds the content-width **Run red team** button: AI-proposed attacks are
written as Python failure modules, validated, simulated against every design
and scored against the no-failure baseline; attacks that break the
recommended design get a fix suggestion — a simulated design that passes the
absolute limits on its own row under the attack (no credit for a baseline that
already fails) and has at least 80% power to detect your effect — or "No
design both holds up and has enough power to detect your effect". The 80% bar
is deliberately higher than the 50% floor `summary.py` uses to call the "if
everything goes to plan" cell "Works" / "Too small to detect": a crash-test
cell says how much can go wrong, while a fix suggestion tells you to switch
designs, so it asks for enough power to actually detect the effect. The
**Downloads** section offers a pre-registration download and a plain-language
report in English or Spanish. Two demo scenarios: a delivery-fee marketplace
and B2B SaaS upgrades (account-level randomization).

## Evaluation

17 hand-labelled scenarios ([docs/benchmark-scenarios.md](docs/benchmark-scenarios.md),
S1–S5 golden) run through three arms: (a) a standard power calculator that
always recommends a user-level A/B test, (b) a plain LLM call with the
question only, and (c) this app's full pipeline (intake → plan → simulation
+ sweeps → recommendation + second-model check). A decision is wrong when the
design is not in the answer key's accepted set or the key's main risk is
missed. Latest run (`main` @ `24b8249`, 2026-12-20,
[report](docs/benchmarks/benchmark-comparison-2026-12-20-final.md),
[run notes](docs/benchmarks/benchmark-run-notes-2026-12-20-final.md)):

| Arm | Right design | Main risk flagged | Wrong-decision rate |
| --- | --- | --- | --- |
| (a) Power calculator + user-level | 9/17 (53%) | 2/14 | 14/17 (82%) |
| (b) Plain LLM (question only) | 11/17 (65%) | 12/14 | 7/17 (41%) |
| (c) This app | **14/17 (82%)** | 8/14 | 8/17 (47%) |

Golden set S1–S5: 5/5 right design. Median 80 s (26 s of model time) and 41k
tokens per question; 3 Recommend fallbacks (S1, S4, S9 — card-rule checks
after retry), no errors. The app picks the right design most often; the plain
LLM still names the main risk more often — the gap is risks the plan adds
without a reason (spurious "shared resource" leaks), risks it misses (wrong
metric, unit mismatch), and S1's fallback card losing its spillover flag.
Risk detection is keyword-based; see the run notes for the per-scenario audit.

A separate, locked held-out set of five real published experiments (H1–H5,
[docs/held-out-scenarios.md](docs/held-out-scenarios.md)) was run once on
2026-12-20 ([report](docs/benchmarks/held-out-comparison-2026-12-20.md)):
both the app and the plain LLM got 5/5 right design and 1/5 wrong decisions
(the wrong one, H4, is a key–scenario mismatch; see the report's grading
notes). Held-out results are reported separately and were not used for tuning.

## Stack

Python (NumPy, pandas, statsmodels), Streamlit, Nexus Auto.

## Team and shifts

Two builders, ~5 hours each per day in separate shifts, ~60 person-hours by
Saturday.

| Role | Owns |
| --- | --- |
| Stats lead | Synthetic data, designs, failure modes, Monte Carlo metrics, statistical tests, demo narrative |
| Eng lead | Repo and CI, Nexus setup, agent layer, routing log, Streamlit UI, deployment, video capture |

Shifts don't overlap, so the [interface contract](docs/interface-contract.md)
and the [handoff log](HANDOFF.md) carry the coordination.

## Schedule and milestones

Full day-by-day plan: [docs/build-plan.md](docs/build-plan.md).

- **Mon Dec 14** — both MVP designs pass validation; app shows stub results
- **Tue Dec 15** — one question runs end to end in the terminal
- **Wed Dec 16** — MVP live at a public URL
- **Fri Dec 18** — 4 designs × 3 failure modes pass tests; red team runs end to end; benchmark and baseline results in
- **Sat Dec 19 noon** — feature freeze; demo footage recorded
- **Sun Dec 20** — video edited and submitted

## Testing

Three layers, all in CI on every push; nothing reaches the deployed app with a
red build.

| Layer | Checks | Pass rule |
| --- | --- | --- |
| Statistical | Each design × failure cell, fixed seeds, 500 runs | No failure: bias < 5% of true effect, CI coverage 93–97%. Null: false-positive rate 3–7%. Each failure moves results in the expected direction |
| Agent | The 5 golden questions | Spec JSON has every required field; recommendation names the expected design |
| End to end | Golden question 1 in the deployed app | The crash test renders (on Community Cloud the full run takes ~2–3 minutes) |

Demo speed target: the default grid finishes in under 30 seconds (the real
200-run grid takes ~2–3 minutes on Community Cloud; the demo video time-lapses
the wait).

Manual paste-and-check scenarios for the app (intake, conflicts, defaults,
both demo stories) live in [docs/test-cases.md](docs/test-cases.md).

## Project layout

| Path | Purpose |
| --- | --- |
| `app.py` | Thin Streamlit launcher (imports the UI only under `__main__`, so spawned simulation workers stay small) |
| `src/experiment_flight_sim/app_ui.py` | Streamlit UI: landing page (hero, "How it works" cards, Start button), chat intake below the hero, 5-step bar, confirm card, then the results workspace (recommendation card + "Checked by a second model." line, crash test, Show the math with charts and table details, routing log, red team card, downloads) |
| `src/experiment_flight_sim/` | Simulation engine (`simulation.py`, `engine.py`, `data.py`), designs (`designs/`: user_level, switchback, geo, cuped), failure plug-ins (`failures/`), validation, sweeps and block-length sweep (`sweeps.py`), analytic power check (`analytic.py`), intake (`intake.py`), Plan step (`plan.py`), crash-test wording and guardrails (`summary.py`), results-page rendering (`results_view.py`), labels (`labels.py`), recommendation and second-opinion review (`recommend.py`), red team (`redteam.py`, `redteam_score.py`, `redteam_sandbox.py`), plain-language report EN/ES (`report.py`), demo example loader (`demo_examples.py`), Nexus client, routing log |
| `tests/` | Contract, design (incl. CUPED), failure, sweep, summary, results-view, red-team, Plan, routing, intake, recommendation/review, report, app, and Nexus tests (offline) |
| `scripts/` | Evaluation harnesses: `benchmark_baseline.py` (S1–S17 arms a/b/c), `heldout_harness.py` (H1–H5 arms b/c), `llm_judge_benchmark.py` (LLM-judge cross-check), `live_smoke_harness.py`, `live_redteam_harness.py`, `audit_numbers.py`; `build_demo_examples.py` generates the pre-computed demo snapshots |
| `examples/` | Pre-computed demo example snapshots (S1, S5) loaded by the landing-page buttons; real pipeline results, no runtime model calls |
| `docs/README.md` | Index of all documentation |
| `docs/spec.md` | Product spec: pitch, scenarios, intake, designs, failure modes, outputs, agent flow, evaluation |
| `docs/build-plan.md` | Roles, day-by-day schedule, testing, evaluation, stretch features |
| `docs/interface-contract.md` | `run_simulation` signature, spec keys, returned columns, sweep layers, plug-in rules |
| `docs/plain-language.md` | Wording and verdict rules for the results page |
| `docs/red-team-spec.md` | Red team agent: propose → write → validate → score → fix suggestion |
| `docs/benchmark-scenarios.md` | The 17 hand-labelled S1–S17 evaluation scenarios and answer key |
| `docs/held-out-scenarios.md` | The locked H1–H5 held-out cases (real published experiments) |
| `docs/test-cases.md` | Manual paste-and-check app test cases |
| `docs/demo-script.md` | Demo video script with the final benchmark numbers |
| `docs/backlog.md` | Open items, decisions needed, benchmark findings |
| `docs/benchmarks/` | Dated benchmark reports, raw JSON, run logs/notes, LLM-judge cross-check, held-out report |
| `docs/runs/` | Dated app run records (audit, golden run, deployed check, live smoke test) |
| `docs/decisions/` | Short decision records (ADR-style) |
| `docs/mockups/` | Results-page mockups |
| `docs/archive/` | Superseded planning notes |
| `HANDOFF.md` | Shift-by-shift handoff log (newest first) |

## Getting started

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
streamlit run app.py
```

Optional environment variables:

- `EFS_APP_RUNS` — runs per design × failure cell in the app (default `200`;
  the UI tests set `10` to stay fast).
- `EFS_JOBS` — number of simulation worker processes (default: CPU count,
  capped by free container memory so the ~1 GB Streamlit Community Cloud box
  does not get OOM-killed; `1` forces sequential).

### Chat intake (Nexus Auto)

The app opens on the landing page; **Start crash-testing your experiment**
opens the chat intake below the hero (the hero stays). The app interviews you
in chat and fills the spec from your answers, then switches to a results
workspace that opens with a compact summary of your question ("Edit setup"
returns to the chat; "New experiment" returns to the landing page).
The Recommend and second-opinion Review steps also call Nexus Auto.

The API key is app-hosted: put `FIREWORKS_API_KEY` in Streamlit secrets
(`.streamlit/secrets.toml` locally, or the app's secrets in Streamlit Cloud).
For local development the environment variable or a gitignored `.env` file
still works as a fallback:

```bash
echo 'FIREWORKS_API_KEY=fw-...' > .env   # .env is gitignored
```

The real engine runs all four designs — `user_level`, `switchback`, `geo`
(cluster-level) and `cuped` (pre-period covariate adjustment) — across the
`none`, `spillover`, `srm`, `peeking`, and `carryover` failure modes. The
Plan step chooses from `none`, `spillover`, `srm`, `peeking`, and `carryover`;
the cut `novelty` failure mode is the only placeholder left.

## Open items

- Per-transaction baseline period (a per-transaction metric still defaults to
  a weekly period; deferred).
- A hard cap on `n_users` size.
- Intake does not yet ask how often results will be checked (the peeking sweep
  covers 2–28 looks; the default is 7).
- Red team fix suggestions name a surviving simulated design; parameter
  re-tuning (longer turns, bigger clusters) is not built.

## Author

Mayarak Quintero and Marc Richardson

## License

TBD.
