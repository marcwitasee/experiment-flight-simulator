# Backlog

Open items after the 2026-12-18 integration work. Newest requests first.

## Requested by Marc — 2026-12-18

### Results page layout and hierarchy
- Break the results page up with more headers; give it a clearer visual
  hierarchy.
- Move the **Show the math** section up: directly below the **Crash test**
  and above the **Red team** section.
- Buttons (download buttons etc.) should not stretch across the full screen
  width.
- Where: `app_ui.py` results stage, `results_view.py`, `step_bar_html`.

### Progress bar only shows at the end
- The 5-step bar at the top only renders once the results exist (the red team
  step is the only one that updates it live), so it does not show progress
  during plan / simulation / recommendation.
- Make it reflect the stages as they actually run: intake → plan →
  simulate + sweeps → recommend (+ review) → red team.
- Where: `app_ui.py` (`step_bar_html` calls and the `st.spinner` blocks).

### Visual polish / theme
- The app looks dull; needs more "pop and wow".
- An earlier Fireworks-themed reskin (branch `theme-exploration`, commit
  `63a528b`: `.streamlit/config.toml` + `src/experiment_flight_sim/theme.py`)
  did not work well — find a more effective way to style Streamlit (custom
  CSS injected via `st.markdown`, theme config, component-level styling;
  check both light and dark).

## Known gaps from the 2026-12-18 benchmark / live runs

- **Intake never asks how often results will be checked** (benchmark rule I2):
  `peek_daily` stays at the default 7 and the peeking sweep covers 2–28 looks.
- **Red-team fixes name a surviving design only**; parameter re-tuning
  (longer turns, bigger clusters) is not built.
- **Plan over-includes failure modes** on easy cases (benchmark P5): peeking /
  SRM added without a reason from the question (e.g. S2, S7, S13, S16, S17);
  S6 switched to switchback although the user said nothing is shared.
- **Geo vs switchback with few clusters** (S15, S17): the simulator shows geo
  as low-power with 10–25 clusters and prefers switchback; the answer key
  expects geo. Check whether that is the intended statistical call.
- **S8 intake default**: a per-day customer count ("1,800 customers a day")
  is declined as a visit rate, so `n_users` falls back to 50,000 and the
  low-power risk is missed.
- **CUPED under SRM**: in the simulator CUPED roughly halves SRM bias; check
  whether Recommend should let CUPED substitute for the SRM fix (randomize
  only eligible users, check SRM, ITT fallback).
- **S9 CUPED power**: at the scenario's low order rate the simulated CUPED
  power equals user_level, so the app does not recommend CUPED (the answer key
  expects it).
- **Per-transaction baseline period** still defaults to weekly.
- **No hard cap on `n_users`**.
- **Demo script / README**: fill the `[BENCHMARK: …]` placeholders and the
  README evaluation numbers from the final benchmark run.
