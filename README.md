# Experiment Flight Simulator

A flight simulator for experiments: crash-test an A/B test design against
simulated failure scenarios before spending weeks of traffic on it.

Built for the **Fireworks Ultra-fast Buildathon** (Indie track), Dec 14–20, 2026.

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

## Getting started

<!-- Commands to install dependencies and run the app. Fill in once the code scaffold lands. -->

## Project layout

| Path | Purpose |
| --- | --- |
| `docs/spec.md` | Full one-page spec: scenario, designs, failure modes, outputs, validation |
| `docs/decisions/` | Short decision records (ADR-style) |

## Build plan

- **Wed:** must-have designs (user-level, switchback) and failure modes (spillover, SRM, peeking) pass validation.
- **Thu–Sat:** stretch designs (geo/cluster, CUPED) and failure modes (novelty decay, carryover) added only after passing validation.
- **Mon Dec 21, 1:59 AM (Mexico City):** demo video due.

## Author

Mayarak Quintero

## License

TBD.
