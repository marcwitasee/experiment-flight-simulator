# Experiment Flight Simulator

[![CI](https://github.com/marcwitasee/experiment-flight-simulator/actions/workflows/ci.yml/badge.svg)](https://github.com/marcwitasee/experiment-flight-simulator/actions/workflows/ci.yml)

A flight simulator for experiments: crash-test an A/B test design against
simulated failure scenarios before spending weeks of traffic on it.

Built for the **Fireworks Ultra-fast Buildathon** (Indie track). Build window
Dec 14–20, 2026; submission due Dec 21, 1:59 AM Mexico City time.

## Problem

A product manager wants to test free delivery against the current fee. A bad
design — user-level randomization in a marketplace with shared couriers, say —
wastes four weeks of traffic and returns the wrong answer. Teams without a
dedicated experimentation platform have no cheap way to find that out before
committing.

## What it does

Given a plain-English experiment question, the app:

1. **Parses** it into a structured spec (metric, baseline, effect, traffic, duration).
2. **Plans** candidate designs and relevant failure modes from a validated library.
3. **Simulates** 500 runs per design × failure cell (10,000 simulated experiments).
4. **Recommends** a design in plain English, with the runtime needed and remaining risks.

It reports bias, false-positive rate, power, and CI coverage per cell in a
heatmap, plus a routing log showing which model ran each agent step.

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
| Statistical | Each design × failure cell, fixed seeds, 500 runs | No failure: bias < 5% of true effect, CI coverage 93–97%. Null: false-positive rate 4–6%. Each failure moves results in the expected direction |
| Agent | The 5 golden questions | Spec JSON has every required field; recommendation names the expected design |
| End to end | Golden question 1 in the deployed app | Runs in under 60 seconds and the heatmap renders |

Demo speed target: the default grid finishes in under 30 seconds.

## Project layout

| Path | Purpose |
| --- | --- |
| `app.py` | Streamlit UI: chat intake, controls, heatmap, results, routing log |
| `src/experiment_flight_sim/` | Simulation engine (stub until Day 2), intake schema, Nexus client, routing log |
| `tests/` | Contract tests for `run_simulation` |
| `docs/spec.md` | Product spec: scenario, designs, failure modes, outputs, validation |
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

With a Fireworks key, the app interviews you in chat and fills the spec from
your answers. Without a key it falls back to the manual sidebar form.

```bash
echo 'FIREWORKS_API_KEY=fw-...' > .env   # .env is gitignored
```

The app currently runs against the stub engine, so every simulation number is
synthetic.

## Author

Mayarak Quintero and Marc Richardson

## License

TBD.
