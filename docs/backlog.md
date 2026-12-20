# Backlog

Open items and decisions after the final build (2026-12-20). Newest first.

## Found in live testing — 2026-12-19

### Second-opinion note under the recommendation card
- The grey line under the card ("Second-opinion check: revised (…)", "kept
  (…)", "Second opinion disagrees: …") reads like a debugging statement and
  confuses the user. Change it to just **"Checked by a second model."** — no
  revised/kept bookkeeping and no reasoning.
- Where: `results_view.review_note_html` (rendered in `app_ui.py` under the
  recommendation card). The detailed outcome stays in `ReviewResult` and the
  `Review` row of the routing log.
- **Done** — branch `overnight-fixes` (2026-12-19); shows `🔎 Checked by a
  second model.` when the review ran, nothing when it was unavailable.

### Plan rationale leaks internal field names
- Show the math → "Why these simulations" → Designs shows raw model text
  like "cuped is not simulated because it is unavailable and
  facts.pre_period_data is null" (S1 live run). It is really the CUPED gate
  working ("no past data on the same users was mentioned"), but it reads like
  a system error.
- Fix the Plan prompt (and/or `_clean_rationale`) so the rationale is plain
  words: no `facts.*` keys, no "unavailable"/"null" — e.g. "CUPED was left
  out because no past data on the same users was mentioned."
- Where: `plan.py` (`PLAN_SYSTEM_PROMPT` rationale rules, `_clean_rationale`),
  rendered in `app_ui.py` Show the math.
- **Done** — branch `overnight-fixes` (2026-12-19); prompt rule plus
  `_plain_reason` cleanup.

### Demo script names the old results-page layout
- `docs/demo-script.md` still quotes the old expander labels ("Crash test —
  ✅/⚠️/❌ grid…", "Show the math — raw numbers…") and the old order (Crash
  test → Red team → Show the math). Update it to the new headers/expanders
  ("Crash test" → "Show the ✅/⚠️/❌ grid…", "Show the math" → "Raw numbers,
  sweeps…") and the new order (Crash test → Show the math → Red team →
  Downloads), plus the content-width buttons.
- **Done** — branch `overnight-fixes` (2026-12-19); demo script, test cases
  and README updated (landing beat added, total still 2:45).

### More live-testing findings (overnight, branch `overnight-fixes`)

Fixed on the branch (tested, full suite green):
- Intake progress line showed raw keys ("Extracted: `n_users_basis`…"); now
  "Got so far: business, change… · still needed: …".
- Plan rationale was hard-cut mid-word ("which are t"); now clipped at a word.
- Routing log showed ~0 s for Simulate / Sweep / Block sweep after any rerun
  (cache hits); first-run timings are now kept for the setup.
- Routing log missed the red team steps on the run that clicked "Run red
  team" (Show the math renders above the red team); now filled at page end.
- Charts: ±2 standard-error noise bars (geo's "trend" under spillover is
  visibly noise), y-axis follows the estimates (long bars clip), clean
  line-symbol legend on the block chart, whole-number x labels.

Open (need a decision):
- **Intake guesses the assignment level.** "Raise the fee in 20 cities" was
  stored as `target_level=location` ("the change assigned city by city")
  without asking, which drops the split-people design (and the S1 demo's
  "~70% of the real effect" story). The prompt says to ask, naming every
  level; consider a code check that `target_level` was answered explicitly.
- **Stale intake transcript during the run.** After "Run simulation" the
  faded chat and confirm card stay visible under the spinners for the
  ~1–3 min of Plan/Simulate (Streamlit keeps stale elements until the run
  ends). Cosmetic but visible in the demo; options: render placeholders that
  cover the old slots, or a CSS rule for stale chat/form containers.
- **Peeking sweep chart defaults to Bias %.** Peeking breaks through false
  positives (bias stays ~0), so the default view is flat and uninformative;
  consider FPR as the default measure for the peeking chart only (you chose
  bias as the default overall).
- See `docs/benchmarks/benchmark-run-notes-2026-12-19-main.md` for the card issues
  (noise quoted as bias, S15 sign flip, S17 block-length mismatch).

## Pre-submit (Sun Dec 20) — from `docs/build-plan.md`

- Reboot the Cloud app from Manage app after every push to `main` (the hot
  update keeps old package modules loaded).
- Fresh-browser check of the deployed app with no login.
- Run golden S1–S5 on the deployed app and record pass/fail.
- Record the 2–3 min demo video (must show the routing log), edit it.
- Submit on HackerSquad before Dec 21, 1:59 AM Mexico City time.

## Decisions needed from Marc

- Red-team default attack intensities are very aggressive (~7,608% bias) and
  land as "couldn't score" under the 300% plausibility cap. Tone down the
  default intensities, or change the cap? (Stats-lead question, 2026-12-18
  handoff.)
- Other stats-lead questions from the 2026-12-18 handoff: edits to
  `results_view.py` / `recommend.py` jargon check (accepted), intake peeking
  question wording (see "Other known gaps"), benchmark comparison (done).

## Requested by Marc — 2026-12-18

### Results page layout and hierarchy
- Break the results page up with more headers; give it a clearer visual
  hierarchy.
- Move the **Show the math** section up: directly below the **Crash test**
  and above the **Red team** section.
- Buttons (download buttons etc.) should not stretch across the full screen
  width.
- Where: `app_ui.py` results stage, `results_view.py`, `step_bar_html`.
- **Done** — commit `ba93cd5` (2026-12-19).

### Progress bar only shows at the end
- The 5-step bar at the top only renders once the results exist (the red team
  step is the only one that updates it live), so it does not show progress
  during plan / simulation / recommendation.
- Make it reflect the stages as they actually run: intake → plan →
  simulate + sweeps → recommend (+ review) → red team.
- Where: `app_ui.py` (`step_bar_html` calls and the `st.spinner` blocks).
- **Done** — commit `ba93cd5` (2026-12-19).

### Visual polish / theme
- The app looks dull; needs more "pop and wow".
- An earlier Fireworks-themed reskin (branch `theme-exploration`, commit
  `63a528b`: `.streamlit/config.toml` + `src/experiment_flight_sim/theme.py`)
  did not work well — find a more effective way to style Streamlit (custom
  CSS injected via `st.markdown`, theme config, component-level styling;
  check both light and dark).

## Final benchmark run — 2026-12-20 `main` (`24b8249`, Preflight Lab)

Full audit: `docs/benchmarks/benchmark-run-notes-2026-12-20-final.md`; report
`docs/benchmarks/benchmark-comparison-2026-12-20-final.md`. Ours: right design
**14/17 (82%)**, main risk 8/14, wrong decisions 8/17 (47%) — plain LLM 41%,
power calculator 82%. Golden S1–S5: 5/5 right design. Median 80 s / 41k
tokens. Open issues from this run (owners in the notes):
- **Recommend fallbacks on card rules (S1, S4, S9):** S1's deterministic
  fallback card does not name spillover, so a golden scenario became a wrong
  decision. The fallback card should carry the key risk, or one failed check
  should not discard the whole model card.
- **S12 card argues against its own design:** design `user_level`, why says
  taking turns by city is safer. Card rules should reject a why that
  recommends another design.
- **P5 spurious interference persists:** S6, S7, S11, S14 add spillover with
  nothing shared; S6 and S14 lose their designs (switchback).
- **Missed main risks:** S5 (spillover HIGH), S8 (low power), S16 (wrong
  metric), S17 (unit mismatch).
- **S8 per-day count:** 300 customers/day kept as `n_users=300` (basis day)
  → 100% power, so no low-power risk named.
- **S15:** expected geo, got switchback (10 regions is low-power in the sim).

## Benchmark rerun — 2026-12-19 `main` (`8e99cdf`)

Full audit: `docs/benchmarks/benchmark-run-notes-2026-12-19-main.md`. Ours: right design
12/17 (71%), main risk 8/14, wrong decisions 8/17 (47%) — plain LLM 41%,
power calculator 82%. New issues from this run (owners in the notes):
- Recommend presents Monte Carlo noise in a no-failure cell as a real error
  (S13 "reads about 9% high"; S15 geo "about 20%") and flipped a sign (S15
  "underestimates" vs grid +20.1%). **Fixed** by the Sunday card checks
  (numbers must match the recorded data).
- S17: `sweep_block_days` picks 3-day blocks (−15% bias, "unbiased" only by
  noise width) while the card says 7 days; small print and pre-registration
  use 3 days. **Fixed** — Sunday 4c picks the lowest-bias length that fits
  the test; final run: S17 geo, no block sweep.
- Intake repeats the per-period "unique customers over the test?" follow-up
  (asked 3× on S1). Still open (not re-checked in the final run).
- Still open from below: P5 spurious interference (S4, S6, S7, S11, S14,
  S16), missed main risks (S5, S8, S16, S17).

## Benchmark findings — 2026-12-18/19

Source: `docs/benchmarks/benchmark-comparison-2026-12-19-cuped-gated.md` (latest) and
`docs/benchmarks/benchmark-comparison-2026-12-18*.md` (history). 17 scenarios; a wrong
decision = the design is not in the accepted set OR the answer key's main risk
is missed.

| Arm | Right design | Main risk flagged | Wrong decisions |
| --- | --- | --- | --- |
| (a) power calculator + user_level | 9/17 | 2/14 | 14/17 (82%) |
| (b) plain LLM (question only) | 11/17 | 12/14 | 7/17 (41%) |
| (c) ours | 9/17 | 11/14 | 10/17 (59%) |

- Run history for ours: 9/17 wrong (pre-integration) → 11/17 (integration
  build: CUPED recommended without pre-period data) → 10/17 (CUPED gated on
  the new `pre_period_data` intake fact). No LLM fallbacks in the last two
  runs.
- LLM-judge cross-check (`docs/benchmarks/benchmark-llm-judge-2026-12-18.md`, first
  run): right-design verdicts agree 17/17 for ours; the keyword rubric is
  more generous on "main risk flagged" for ours (judge 50% vs keyword 71%)
  and for plain LLM (57% vs 86%).
- Why ours trails the plain LLM: the scenarios are textbook-shaped and a
  plain LLM recalls the standard answer without justifying it; our system
  sometimes overrides the textbook answer with its simulated numbers, and
  Plan adds risks/failures the question gives no reason for.

### Where the 10 wrong decisions come from

- **Plan over-infers interference / adds failure modes without a reason
  (P5)** — most of the 10: S4, S6, S12, S13, S14, S15, S17 get switchback.
  S6 says nothing is shared, yet Plan added spillover/SRM/peeking/carryover;
  S13/S14 are easy user-level cases. Spurious peeking/SRM also appear on S2,
  S7, S13, S16, S17. Tightening the Plan prompt on P5 is the highest-payoff
  fix (likely recovers S4, S6, S13, S14).
- **Genuine sim-vs-answer-key disagreements**: S15/S17 expect geo, but with
  10–25 clusters the simulator shows geo as low-power and prefers switchback;
  S12's scripted user mentions a shared dispatch pool, making switchback
  defensible. Stats-lead call: is geo's small-cluster power intended, or is
  the answer key wrong for these two?
- **S9 (CUPED)**: the key expects cuped; the sim shows CUPED power equal to
  user_level at the scenario's low order rate, so it recommends user_level.
  `pre_days` defaults to the test length (21 days) although the user said
  they have 3 months of history — capture the pre-period length and re-check.
- **Wording / reviewer flakiness**: the reviewer rewrites the card text on
  all 17 scenarios, and risk detection is keyword-based; S5's risk flag
  flipped False this run, S16's wrong-metric pushback was missed.
- **S8 intake default**: a per-day customer count ("1,800 customers a day")
  is declined as a visit rate, so `n_users` falls back to 50,000 and the
  low-power risk is missed (risk flag now passes via the reviewer's text).
- **CUPED under SRM**: in the simulator CUPED roughly halves SRM bias (S11:
  user_level 163% vs cuped 85% at 20% lost); check whether Recommend should
  let CUPED substitute for the SRM fix (randomize only eligible users, check
  SRM, ITT fallback).

## Other known gaps

- **Intake never asks how often results will be checked** (benchmark rule I2):
  `peek_daily` stays at the default 7 and the peeking sweep covers 2–28 looks.
- **Red-team fixes name a surviving design only**; parameter re-tuning
  (longer turns, bigger clusters) is not built.
- **Per-transaction baseline period** still defaults to weekly.
- **No hard cap on `n_users`**.
- **Demo script / README**: fill the `[BENCHMARK: …]` placeholders and the
  README evaluation numbers from the final benchmark run. **Done** — updated
  from `docs/benchmarks/benchmark-comparison-2026-12-20-final.md` (2026-12-20).
