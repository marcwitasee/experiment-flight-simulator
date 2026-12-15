# 0001: Stack — Python, Streamlit, Nexus Auto

- **Date:** 2026-12-13
- **Status:** accepted

## Context

A buildathon project with a 7-day window. Needs Monte Carlo simulation over
10,000 experiments per demo run, a UI fast enough to show a heatmap, and an
LLM agent whose routing decisions are visible in the demo.

## Decision

- **Python (NumPy, pandas, statsmodels)** for simulation and estimators — the
  statistical libraries are mature and the compute is local.
- **Streamlit** for the UI — fastest path from a results table to an interactive
  heatmap with controls.
- **Nexus Auto** for model routing across the agent's parse/plan/recommend steps.

## Consequences

- Simulations must stay fast enough for a live demo (500 runs per cell).
- No separate frontend; Streamlit's interaction model limits UI polish.
- Open question: whether Nexus Auto exposes the chosen model per call for the
  routing log, or whether steps must be pinned.
