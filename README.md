# Experiment Flight Simulator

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

Given a plain-English experiment question, the app:

1. **Intake** — a chat collects facts about the business and the test (change,
   metric, unit, baseline and period, smallest lift, duration, what users share
   that lets them affect each other, the finest level the change can be
   assigned at, and the counts at those levels), keeps asking until the
   required facts are filled or declined (then falls back to labelled
   defaults), and confirms the setup before anything runs. It never asks the
   user to choose a design and never recommends one.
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
4. **Recommend** — a plain-language recommendation at the top of the results
   page, with the runtime needed and the remaining risks. The agent pushes back
   when the standard-practice design fails; it gets the plan rationale, the
   sweep summary and the block-length sweep, and follows the step rules in
   [docs/benchmark-scenarios.md](docs/benchmark-scenarios.md).

The results page then shows a **design × failure matrix** in plain words
("Holds up at every level tested", "Breaks at typical levels — ~27% low"),
coloured red (fails at mild or typical strength), amber (only breaks when the
problem is severe), green (holds across the tested range) or grey (couldn't
simulate). When `srm` is planned it appears as one red bar under the matrix;
otherwise the SRM guardrail note sits under the recommendation. A collapsed
**See the math** section holds the plan rationale and notes, the metrics, the
failure-intensity sweep tables and the block-length table. The routing log
shows which model ran each agent step. Two demo scenarios: a delivery-fee
marketplace and B2B SaaS upgrades (account-level randomization). A red team
agent (stretch, in progress) attacks the chosen design with AI-written failure
modules.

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
| End to end | Golden question 1 in the deployed app | Runs in under 60 seconds and the matrix renders |

Demo speed target: the default grid finishes in under 30 seconds.

Manual paste-and-check scenarios for the app (intake, conflicts, defaults,
both demo stories) live in [docs/test-cases.md](docs/test-cases.md).

## Project layout

| Path | Purpose |
| --- | --- |
| `app.py` | Thin Streamlit launcher (imports the UI only under `__main__`, so spawned simulation workers stay small) |
| `src/experiment_flight_sim/app_ui.py` | Streamlit UI: chat intake, confirm card, then the results workspace (recommendation, design × failure matrix, See the math, routing log) |
| `src/experiment_flight_sim/` | Simulation engine (`simulation.py`, `engine.py`, `data.py`), designs, failure plug-ins (`failures/`), validation, sweeps and block-length sweep (`sweeps.py`), analytic power check (`analytic.py`), intake (`intake.py`), Plan step (`plan.py`), matrix text/colour (`matrix.py`), recommendation (`recommend.py`), Nexus client, routing log |
| `tests/` | Contract, design, failure, sweep, matrix, Plan, routing, intake, recommendation, app, and Nexus tests (offline) |
| `docs/spec.md` | Product spec: pitch, scenarios, intake, designs, failure modes, agent flow, evaluation |
| `docs/build-plan.md` | Roles, day-by-day schedule, testing, evaluation, stretch features |
| `docs/interface-contract.md` | `run_simulation` signature, spec keys, returned columns, plug-in rules |
| `docs/decisions/` | Short decision records (ADR-style) |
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

The app interviews you in chat and fills the spec from your answers, then
switches to a results workspace with the chat docked as a read-only transcript
("Edit setup" returns to the chat; "New experiment" starts fresh). The
Recommend step also calls Nexus Auto.

The API key is app-hosted: put `FIREWORKS_API_KEY` in Streamlit secrets
(`.streamlit/secrets.toml` locally, or the app's secrets in Streamlit Cloud).
For local development the environment variable or a gitignored `.env` file
still works as a fallback:

```bash
echo 'FIREWORKS_API_KEY=fw-...' > .env   # .env is gitignored
```

The real engine runs `user_level` and `switchback` designs across the `none`,
`spillover`, `srm`, `peeking`, and `carryover` failure modes. The Plan step
chooses from `none`, `spillover`, `srm`, `peeking`, and `carryover`; `geo`,
`cuped`, and the `novelty` failure mode have no plug-in yet and still return
placeholder numbers, so Plan gates `geo`/`cuped` out (`is_simulated(design,
"none")` turns them on automatically when a real plug-in lands).

## Open items

- Per-transaction baseline period (a per-transaction metric still defaults to
  a weekly period; deferred).
- A hard cap on `n_users` size.
- Real geo/cluster and CUPED designs (currently gated out of the Plan).
- Red team agent (in progress).

## Author

Mayarak Quintero and Marc Richardson

## License

TBD.
