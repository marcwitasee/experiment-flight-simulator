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

## S1 re-run with failure-intensity sweeps (`main` @ `84891fc`)

**Result: PASS on the recommendation, FAIL on speed.**

- First attempt after the sweep merge (PR #4) crashed with the same silent
  "Oh no. Error running app": spawned workers re-imported `app.py`, which
  imported Streamlit, so each worker was too big for the ~1 GB container.
  Fixed in PR #5 (thin `app.py` launcher, UI moved to
  `experiment_flight_sim/app_ui.py`); rebooted; second attempt ran end to end.
- Intake: one turn this time, all fields correct (`user`, 50,000 units,
  20 clusters, 2,500/cluster, 28 days, 0.8/week, 3%).
- Recommendation: **switchback** (matches the S1 answer key). It cites the
  sweep: user-level "breaks once 10% of the lift leaks"; switchback still
  fails under carryover (breaks at 0.25) and peeking (breaks at 2 looks).
  Remaining risks: peeking, carryover. The sweep summary fixed the earlier
  mismatch.
- Routing log: Parse 2.1 s · Simulate 43.2 s · Sweep 155.2 s ·
  Recommend 2.7 s = **203 s end to end** (target: 60 s).
- Break-even summary shown in the app:

  | failure | user_level | switchback |
  | --- | --- | --- |
  | spillover (5–50% leak) | breaks at 10% (bias) | never breaks |
  | peeking (2–28 looks) | breaks at 2 looks (FPR) | breaks at 2 looks (FPR) |
  | carryover (25–75%) | never breaks | breaks at 25% (bias, coverage) |

### Broken or off

1. **Heatmap colors are inverted** (pre-existing). In `_heatmap` a larger
   magnitude gives *more green* (`green = 70 + 130t`), so the worst cells
   (user-level spillover −27.2%, switchback carryover −34.6%) are green and
   the near-zero cells red, the opposite of the caption ("darker red means
   further from the true effect").
2. **Runtime is 3.4 min.** The sweep alone is 155 s on 3 memory-capped
   workers. The only feedback is a greyed-out confirm card and a small
   "Running…" icon; it looks hung.
3. **First message after a reboot was lost.** The S1 prompt sent right after
   the app came back did not appear in the chat; it had to be sent again.
   Probably the websocket reconnecting; worth a retry or a "connecting" guard.
4. **Intake asked a question and marked ready in the same turn.** The reply
   ended "are you randomizing individual customers, or whole cities?" but the
   confirm card was already shown with unit = `user`. The answer to its own
   question was assumed, not asked.
5. **Breaks column contradicts the caption.** Switchback × spillover shows
   "Breaks ✓ (coverage)" at 10% (coverage 0.925), while the caption says it
   never breaks (the stays-broken rule ignores an isolated row). Correct
   per the rule, but confusing on screen.
6. **Monte Carlo noise sits on the pass-rule boundary at 200 runs.**
   User-level with no failure already has FPR 0.07; user-level × carryover
   "fails" at 75% on FPR 0.08 although carryover cannot affect a user-level
   test; user-level × peeking at 2 looks is 0.075. The 7% FPR / 93% coverage
   cut-offs are within ~1 SE of 5%/95% at 200 runs (SE ≈ 1.5 points).
7. **Peeking "breaks at 2 looks" is the bottom of the grid,** not a measured
   threshold: there is no 1-look (no peeking) point, so the caption cannot
   say "fine up to N looks".
8. **Wording:** the Recommend text says "18% at 7 daily looks", because the
   spec key is `peek_daily`; it is 7 looks over 28 days. The sweep header
   also shows the raw key `peek_daily`.
9. **Duplicate work:** each sweep re-simulates its default-intensity point
   (identical seed to the grid cell), 6 of the 26 sweep cells.
10. **Switchback is still only simulated with 1-day blocks.** Recommend says
    "plan for the full 28 days" with switchback but cannot suggest longer
    blocks, because `sweep_block_days` is not in the app.

### Improvements for later iterations

- **Speed:** reuse the grid cells as the default-intensity sweep points;
  run sweeps at 100 runs (or adaptive: more runs only near a threshold);
  run the grid first, show it, then fill in sweeps in the background with a
  per-cell progress bar; consider a bigger instance than Community Cloud.
- **Statistics:** judge break-even with Monte Carlo confidence bounds
  (e.g. FPR lower bound > 7%) instead of point estimates; add a zero /
  1-look point to each sweep so the "safe" end is measured; interpolate the
  threshold between grid points.
- **UI:** fix the heatmap color direction; put the recommendation above the
  sweep tables and collapse each sweep into an expander; add a compact
  break-even matrix (design × failure → "breaks at 10% leak"); hide the
  per-row Breaks flag when the stays-broken rule ignores it; rename
  `peek_daily` to "number of looks" in all user-facing text.
- **Switchback:** add `block_days` as a swept design parameter (or wire
  `sweep_block_days`) so Recommend can say "switch weekly, not daily".
- **Intake:** do not set `ready` while the reply still asks a question; let
  the intake pick likely failure intensities from the question ("manager
  checks daily" → 28 looks) and mark that point in the sweep.

## S2–S5

Not yet run in the deployed app.
