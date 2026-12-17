# Golden set run — deployed app, 2026-12-16

App: https://experiment-flight-simulator-5thoacuuva7xghccgczbz3.streamlit.app/
(Streamlit Community Cloud, `main` @ `c92ef5b`, Python 3.11, app default spec:
200 runs/cell, seed 42).

Golden scenarios are S1–S5 in `docs/benchmark-scenarios.md`.

## S1 — Delivery fee in a shared-driver marketplace

Prompt: the S1 question as written (delivery fee, 20 cities, 50,000 weekly
customers, 0.8 orders/week, 3% lift, 4 weeks).

**Result: PARTIAL.**

- Intake asked 3 follow-ups (randomization unit → city vs switchback; window
  length; per-city size) and then filled the confirm card.
- **Extraction miss:** it recorded `experiment_unit = window`, `n_units = 80`
  (the time windows), `n_clusters = 20`, `units_per_cluster = 4` — expected
  `n_units = 50,000` customers, `units_per_cluster = 2,500`. Same class of
  error as the TC2 note (a count from the conversation landing in `n_units`).
  The fields were corrected by hand on the confirm card before running
  (50,000 / 20 / 2,500).
- Baseline caption correct: "0.8 per week means about 3.20 per unit over your
  28-day test". Randomization unit `window` → designs user_level + switchback,
  preferred switchback (expected).
- Simulation: 8 cells, 1,600 experiments, 200 runs/cell, **50.1 s** on the
  cloud instance (3 workers, memory-capped). Heatmap rendered. Full routing
  log: 6 steps, **61.85 s** end to end (slightly over the 60 s target).
- Numbers match the hand-labeled expectations (within Monte Carlo noise):

  | design | failure | bias % | FPR | power | coverage |
  | --- | --- | --- | --- | --- | --- |
  | user_level | none | 0.8 | 0.070 | 0.945 | 0.960 |
  | user_level | spillover | −27.2 | 0.030 | 0.725 | 0.825 |
  | user_level | peeking | 1.9 | 0.145 | 0.965 | 0.945 |
  | user_level | carryover | 1.6 | 0.040 | 0.960 | 0.950 |
  | switchback | none | −1.7 | 0.050 | 0.970 | 0.950 |
  | switchback | spillover | −0.6 | 0.015 | 0.970 | 0.955 |
  | switchback | peeking | −1.3 | 0.150 | 0.970 | 0.945 |
  | switchback | carryover | −34.6 | 0.050 | 0.970 | 0.480 |

- **Recommendation mismatch:** the Recommend step chose **user_level** over the
  expected **switchback**, arguing switchback is badly biased under carryover
  (−34.6%, coverage 48%) while user_level is stable under carryover but
  biased by spillover (−27.2%) and peeking (FPR 14.5%). Remaining risks
  listed: spillover, peeking. Root cause is the app default `block_days = 1`
  (daily switching); the sweep layer recommends 7-day blocks, which is not
  wired into the app grid. Decision for the team: either simulate switchback
  with longer blocks by default, or accept the pushback as the "right" answer
  and relabel S1.
- SRM guardrail note present; routing log lists deepseek-v4p1-flash-1214-ultrafast
  for the 4 Parse steps and Recommend, local Python for Simulate.

## S2–S5

Not yet run in the deployed app.
