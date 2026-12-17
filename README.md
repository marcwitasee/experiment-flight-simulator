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

1. **Intake** — a chat turns the question into a fixed spec (change, metric,
   unit, baseline, traffic, smallest lift), keeps asking until every field is
   filled or the user declines (then falls back to labelled defaults), and
   confirms the spec before anything runs.
2. **Plan** — chooses candidate designs and failure modes from a validated
   library.
3. **Simulate** — 200 runs per design × failure cell by default (the app's
   interactive setting, ~20 s for the grid; validation and contract tests run
   at 500). Cells run in parallel processes, seeded per cell so results match
   the sequential loop exactly.
4. **Recommend** — a design in plain English, with the runtime needed and
   remaining risks. The agent pushes back when the preferred design is biased.
   A guardrails note under the recommendation covers sample ratio mismatch,
   which breaks every design the same way and so stays out of the grid.

It reports bias, false-positive rate, power, and CI coverage per cell in a
heatmap, plus a routing log showing which model ran each agent step. Two demo
scenarios: a delivery-fee marketplace and B2B SaaS upgrades (account-level
randomization). A red team agent (stretch) attacks the chosen design with
AI-written failure modules.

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
| End to end | Golden question 1 in the deployed app | Runs in under 60 seconds and the heatmap renders |

Demo speed target: the default grid finishes in under 30 seconds.

Manual paste-and-check scenarios for the app (intake, conflicts, defaults,
both demo stories) live in [docs/test-cases.md](docs/test-cases.md).

## Project layout

| Path | Purpose |
| --- | --- |
| `app.py` | Streamlit UI: chat intake, then results workspace (heatmap, results, recommendation, routing log) |
| `src/experiment_flight_sim/` | Simulation engine (`simulation.py`, `engine.py`, `data.py`), designs, failure plug-ins (`failures/`), validation, sweeps (`sweeps.py`), analytic power check (`analytic.py`), intake, recommendation, Nexus client, routing log |
| `tests/` | Contract, design, routing, intake, recommendation, and Nexus tests (offline) |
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
`spillover`, `srm`, `peeking`, and `carryover` failure modes. Cells that have
no plug-in yet (`geo`, `cuped`, and the `novelty` failure mode) still return
placeholder numbers; `is_simulated(design, failure)` tells the UI which cells
are real and which are placeholders.

## Author

Mayarak Quintero and Marc Richardson

## License

TBD.
