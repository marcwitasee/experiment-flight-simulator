# Handoff log

Newest entry at the top. The last 10 minutes of every shift go to a written
handoff here, plus a 10-minute talk at shift change. Before writing: push all
work, and make sure CI is green (or say why it isn't).

The next person reads this note, runs the end-to-end check (golden question 1
in the deployed app), then starts.

> **Docs moved on 2026-12-20:** dated benchmark and held-out reports, raw JSON
> and logs now live in `docs/benchmarks/`, app run records in `docs/runs/`,
> and the old eng-lead to-do in `docs/archive/`. Entries below keep the paths
> they were written with; see `docs/README.md` for the current index.

---

## 2026-12-20 · Final build (Preflight Lab) · `main`

**Done**
- **Renamed to Preflight Lab** in the UI (hero kicker, page title, results
  title) and docs. Package `experiment_flight_sim`, repo name and Streamlit
  URL unchanged.
- **Docs organized:** `docs/benchmarks/` (dated S1–S17 + held-out reports,
  raw JSON, logs/notes, LLM-judge), `docs/runs/` (audit, golden run, deployed
  check, live smoke), `docs/archive/` (old eng-lead to-do), plus
  `docs/README.md` index. Script default paths and links updated.
- **Docs aligned with the final build:** spec, build-plan, interface-contract,
  plain-language, red-team-spec, test-cases, demo-script; backlog updated with
  the final run findings. Benchmark report generator caveats and report-only
  metadata fixed.
- **Final S1–S17 benchmark** (`main` @ `24b8249`, arm c rerun, arms a/b reused
  from 2026-12-19): right design **14/17 (82%)** (was 12/17), main risk 8/14,
  wrong decisions 8/17 (47%); plain LLM 41%, power calculator 82%. Golden
  S1–S5: 5/5 right design. Median 80 s, 41k tokens; 3 Recommend fallbacks
  (S1, S4, S9 — card-rule failures). Report
  `docs/benchmarks/benchmark-comparison-2026-12-20-final.md`, notes
  `docs/benchmarks/benchmark-run-notes-2026-12-20-final.md`, log
  `docs/benchmarks/benchmark-run-log-2026-12-20-final.txt`.
- **Pre-computed demo examples (S1 and S5):** landing-page buttons open the
  full results page instantly from real saved runs in `examples/` (generated
  locally with live Nexus by `scripts/build_demo_examples.py`; S1 uses the
  demo-script answer that the fee can be turned on per customer, so the
  split-people row is in the crash test). Loaded via
  `experiment_flight_sim/demo_examples.py` with no model or simulation calls,
  so they work on the Cloud deployment. `tests/test_demo_examples.py` covers
  the loader, the landing button and the committed snapshots.
- Tests: full suite green; ruff clean.

**Open** (details in `docs/backlog.md` and the final run notes)
- Recommend fallback card can lose the main risk (S1 missed spillover);
  S12 card argues against its own design; P5 spurious interference persists
  (S6, S7, S11, S14); missed main risks (S5, S8, S16, S17); S8 per-day count
  kept as `n_users=300`.
- Deployed app not yet rebooted with the final build; demo video and
  submission still pending.

**Start here next**
- Reboot the Cloud app from Manage app, load the URL logged-out, run golden
  S1–S5, record the demo (script numbers are final), submit on HackerSquad.

---

## 2026-12-19 · Eng lead (evening, Claude unattended) · branch `overnight-fixes`

**Branch state:** local branch `overnight-fixes` (worktree
`.claude/worktrees/overnight-fixes`), off `main` @ `8e99cdf`. **Not pushed,
not merged** — waiting for Marc's review. Full suite green on the branch
(530+ passed, ruff clean); live end-to-end runs done on S1-style and
email-subject cases, incl. red team, FPR toggle, New experiment.

**Done**
- Benchmark arm (c) rerun on `main`: right design 12/17 (71%), main risk
  8/14, wrong decisions 8/17 (47%) — plain LLM 41%, power calculator 82%; no
  errors or fallbacks. Report + raw JSON + console log + per-scenario audit
  (`docs/benchmark-run-notes-2026-12-19-main.md`). README Evaluation section
  and demo-script `[BENCHMARK: …]` numbers filled.
- Backlog fixes: grey note → "🔎 Checked by a second model."; Plan
  rationale in plain words (prompt rule + `_plain_reason` cleanup); demo
  script / test cases / README match the current UI.
- Live-testing fixes: plain intake progress line; word-boundary clipping of
  rationale; routing log keeps real simulation seconds and includes red team
  steps on the same run; chart noise bars, y-axis clamp, legend, axis labels.

**Decisions / open questions** (details in `docs/backlog.md` and the run notes)
- Intake stores `target_level=location` from "in 20 cities" without asking.
- Stale faded intake transcript shows during the 1–3 min run.
- Peeking sweep chart default (bias vs FPR).
- Recommend quotes Monte Carlo noise as bias and flipped a sign (S15);
  S17 card says 7-day blocks while `best_block_days`=3 feeds the small print
  and pre-registration (stats-lead rule).
- P5 spurious interference still the biggest benchmark drag.

**Start here next shift**
- Review `overnight-fixes` (`git log main..overnight-fixes`), merge to
  `main`, push, reboot the Cloud app, run golden S1–S5 on the deployed app.

---

## 2026-12-19 · Eng lead (late) · branch `results-math-charts` — note for stats lead

**Observation (live S1 run):** the crash-test grid showed switchback
"⚠️ Breaks past 50%" under spillover; earlier S1 runs said switchback never
breaks there. Geo likewise showed "Breaks past 20%".

**No simulation code changed today** (only UI/tests/docs; `git log` on
simulation, sweeps, summary, validation, engine is clean). Spillover only
lifts control units that share a `cluster_id` + `day` with treated units
(`failures/spillover.py`), so switchback and geo — whole groups in one arm —
cannot break under spillover; their sweep rows are fresh repeats of the
no-failure case.

**Cause (likely):** Monte Carlo noise flagged as a break. Each sweep point is
checked with `pass_limits` (at 200 runs: FPR ≤ 8.1%, coverage ≥ 91.9%, bias
limit ~±8.7% at app defaults), 5 points × 3 checks per design. `break_even`
(`sweeps.py`) ignores an isolated noisy point (needs the top two levels to
fail), but `summary.py` lines 159–172 fall back to the lowest broken point
when `break_even` finds no stable threshold — so a single bad top-level point
becomes "Breaks past 50%" / "Breaks past 20%".

**Evidence:** reran switchback × spillover sweep on an S1-like spec (50k, 20
cities, 28 days, 200 runs, seed 42): no point broke, bias −2.0% to +1.6% from
5% to 50% leak, `break_even` threshold None. Not yet confirmed on the exact
live run — check Show the math → People influence each other → Show table
details: expect only the 50% row broken, reason FPR or coverage.

**Suggested fix (stats lead's call; not in backlog):** in `summary.py`, treat
an isolated noisy point as "Never breaks" like `break_even` does (optionally
detail "one noisy point at 50%"), or show "Never breaks" for switchback/geo
under spillover by mechanism.

---

## 2026-12-19 · Stats lead · branch `stats-friday`

**Done** (6 commits on top of `eng-lead-integration`, pushed; no PR yet)
- **CUPED realism** (`a046893`): the pre-period gets its own per-unit gamma
  shock (`PRE_PERIOD_SHAPE = 8` in `designs/cuped.py`), so it is not a
  near-copy of the test period. corr(Y, X) = 0.57 at the app defaults (was
  0.62 there; the 0.92 I reported earlier was the heavy-use 0.8/day case,
  which drops to ~0.80 now). Variance reduction = 1 − ρ²
  (0.324); `validate_design` still passes (bias +3.6%, FPR 5.4%, coverage
  94.4%; power 19% → 25%). `pre_days` added to `SIMULATION_DEFAULTS`
  (approved; default 28). Stale cuped stub entries removed: the cuped ×
  novelty stub cell returns NaN + a note.
- **Fix suggestions** (`f635876`): a suggested design must pass the absolute
  pass limits on its own row under the attack (no baseline credit) and have
  power ≥ 0.8 (`MIN_POWER_FOR_FIX`). Otherwise: "No design both holds up and
  has enough power to detect your effect". `results_view` fallback and demo
  script wording updated.
- **Second-opinion reviewer may change wording only** (`de6ad0d`): a revised
  card that proposes a different design is not adopted; the original card
  stays and a visible "Second opinion disagrees: <reason>" note shows
  (`ReviewResult.disagreement`). Reviewer prompt says wording only.
- **Confirm card** (`ba0231f`): "?" check and the empty-reply `ready` hack
  dropped. Card shows when all required fields are present, no conflicts, and
  the model's ready flag is true; otherwise a "Looks complete: review
  settings" button opens it, so it cannot dead-end.
- Follow-ups: `pre_days` in `CONTRACT_SPEC_KEYS`; benchmark review test
  rewritten for the wording-only rule and the harness records `disagreement`
  (`363c7f6`); UTF-8 file I/O in the benchmark scripts (Windows cp1252
  crashed writing the `→` "What changed" table) and the fallback app test
  timeout 60 → 180 s (measured ~85 s on Windows, ~20 s on Linux) (`d4dde1a`).
- README: red-team paragraph explains the 80% vs 50% power thresholds.

**In progress**
- Nothing mid-flight. **Benchmark arm (c) rerun NOT run**: no
  `FIREWORKS_API_KEY` on the stats-lead machine.

**Tests**: ruff clean; full suite green locally on Windows (473 collected,
pytest exit 0). CI on `stats-friday`: pending.

**Decisions made** (and why)
- Sequential test moved to next steps (plan saved if done).
- 80% power for fix suggestions vs `summary.py`'s 50% "Works / Too small to
  detect" floor is intentional: a fix suggestion tells the user to switch
  designs, so it asks for enough power to actually detect the effect.
  Explained in README.

**For eng lead**
- Write a handoff entry for `eng-lead-integration`.
- Run the benchmark arm (c) rerun on `stats-friday` (needs the API key) and
  share the per-scenario table:
  ```powershell
  Copy-Item docs\benchmark-comparison-2026-12-18-integration.json docs\benchmark-comparison-2026-12-19-stats-friday.json
  $env:PYTHONPATH = "src"
  .venv\Scripts\python.exe scripts\benchmark_baseline.py --arms c --force `
    --results docs\benchmark-comparison-2026-12-19-stats-friday.json `
    --report  docs\benchmark-comparison-2026-12-19-stats-friday.md `
    --compare-to docs\benchmark-comparison-2026-12-18-integration.json `
    --label "stats-friday fixes" --build-note "CUPED pre-period noise; fix suggestions need absolute limits + power >= 0.8; reviewer wording-only; confirm-card ready flag + Looks complete button"
  ```
  (~50–75 min, ~130 Nexus Auto calls, ~666k tokens; resumable without
  `--force`.)
- Merge `eng-lead-integration` + `stats-friday` into `main` and reboot the
  app from Manage app.

**Start here next shift**
- Eng lead: the three items above. Stats lead: read the arm (c) rerun (expect
  S4/S11/S13 to stop recommending CUPED; the reviewer can no longer flip S9),
  then LLM-judge re-grade of arm c (~17 calls), then sequential-test work.

---

## 2026-12-18 · Eng lead (out-of-hours, with subagents) — integration build

**Branch:** `eng-lead-integration` (off `main` @ `0347ca7`; pushed; `main`
untouched). Everything below is merged there and tested together — full suite
green, ruff clean.

**Done**
- **Intake confirm card fix:** the card shows only when every required field
  is resolved, no conflicts, the model's last turn said `ready`, and its reply
  asks no question (a silent complete turn is treated as ready). Stale
  placeholder caption removed.
- **CUPED is a real design** (`designs/cuped.py`): pre-period covariate drawn
  before treatment, pooled theta adjustment. Validation 500 runs: bias +2.2%,
  FPR 4.4%, coverage 96.4%, power 0.296 vs 0.192 for user_level. Gated on the
  new optional intake fact `pre_period_data` (true only when the user says
  they have data on the same users from before the test; never asked as a
  separate question; editable on the confirm card). Plan keeps CUPED only
  when it is true.
- **Stats-lead wording batch:** peeking framed as "Stopping early when it
  looks good"; carryover shows grey "Doesn't apply" for non-switchback
  designs; SRM guardrail card follows the intake risk rating.
- **Second-opinion reviewer:** one more Nexus call (step "Review") checks the
  card against R0–R13; a revised card is adopted only if it passes the same
  validation and jargon checks. Line under the recommendation card.
- **Red-team fix suggestions:** a design that held against the attack,
  crash-test-aware (prefers a survivor that does not break elsewhere).
- **Plain-language report EN/ES** (`report.py`, language radio + download).
- **Fixes from live runs:** geo/switchback empty-cluster 0/0 NaN; Plan/
  Recommend/Review token caps 8192 + one doubled-budget retry on cutoff;
  empty-arm guard in `user_level.relative_lift`; pre-registration plain
  "what is shared".
- **Benchmark baseline comparison** (`scripts/benchmark_baseline.py`, 17
  scenarios × 3 arms; latest: `docs/benchmark-comparison-2026-12-19-cuped-gated.md`):
  power calculator 14/17 wrong, plain LLM 7/17, ours 10/17 (history 9 → 11 → 10).
  LLM-judge cross-check: `docs/benchmark-llm-judge-2026-12-18.md`.
- **Live end-to-end smoke on the integrated build:** S1 → switchback, S5 →
  geo, no errors (`docs/live-smoke-2026-12-18.md`).
- **Docs:** README/spec/contract refreshed, `test-cases.md` rewritten,
  `demo-script.md`, `marketplace-cases.md`, `docs/backlog.md`.

**Decisions made** (and why)
- CUPED feasibility = user_level + `pre_period_data` true (the benchmark
  showed CUPED over-recommended without it: S4/S11/S13 flipped wrong).
- Carryover "Doesn't apply" for all non-switchback designs, not just geo.
- Reviewer revises only when the rewrite passes `parse_recommendation` and
  the jargon check.
- Red-team fix prefers a design that survives the crash test.

**Questions for you / blocked on**
- Stats lead's 4 handoff questions still need Marc's OK (red-team default
  intensities vs 300% cap; edits to `results_view.py` / `recommend.py`
  jargon check — accepted by us; benchmark comparison — done; intake peeking
  question wording — intake still does not ask how often results are checked,
  `peek_daily` stays 7).
- Benchmark: Plan over-includes failures/interference on easy cases (P5) —
  S4, S6, S12, S13, S14, S15, S17 get switchback. Highest-payoff fix.
- S15/S17 answer key expects geo but the simulator shows geo low-power with
  10–25 clusters; stats-lead call whether the sim or the key is right.
- S9: CUPED power equals user_level at the low order rate; `pre_days`
  defaults to the test length (21 days) although the user said 3 months of
  history.
- CUPED under SRM roughly halves SRM bias in the sim — intended?
- The reviewer rewrites card text on all 17 scenarios and keyword risk
  detection is wording-sensitive (S5's risk flag flipped).

**Start here next shift**
- Review and merge `eng-lead-integration` to `main`; then deploy + reboot the
  Cloud app from Manage app; run golden S1–S5 on the deployed app.
- Backlog (Marc's results-page layout / progress-bar / theming requests plus
  benchmark findings): `docs/backlog.md`.
- Fill README evaluation numbers and the `[BENCHMARK: …]` placeholders in
  `docs/demo-script.md` from `docs/benchmark-comparison-2026-12-19-cuped-gated.md`.

---

## 2026-12-18 · Stats lead · ~2.5 h (late shift) (branch `stats-thursday`)

**Done**
- **Red team damage score:** `score_row` uses noise-aware `pass_limits` and a
  baseline-relative rule. When the baseline already fails a metric, the attack
  must be at least one full extra limit worse to count. Verdicts are
  broke / held / couldn't score, each with a plain-language reason (formal
  term in parentheses). There's a 300% plausibility cap. Ranking is against
  the recommended design only.
- His `results_view.py` red-team card now uses these verdicts (I edited it
  during the merge).
- **Geo design-effect test + `analytic.geo_design_effect`:** ~72× noisier than
  splitting customers at app defaults. The ICC of 0.027 comes from our
  `CLUSTER_SD = 0.15` assumption, not real data.
- Merged `main` into `stats-thursday` (`422f246`), 334 tests passing.
- **Benchmark rules:** his 4 conflicts resolved. S6 now expects `user_level`.
  S11 is graded on the outcome, not on module choices. New R13 card format.
- `recommend.py` jargon check now ignores formal terms in parentheses, with
  tests. (His check: text inside parentheses is skipped; jargon outside is
  still rejected, so the Recommend prompt and R13 allow e.g. "underestimates
  the lift (bias)".)
- **Switchback × peeking audit:** 1-day blocks match theory. 7-day blocks had
  a bug: the first look (day 6) has only one block, so the effect isn't
  identified and it gave 80% fake wins. Fixed with a can't-tell guard
  (p = 1); now 7% at 2 looks. Rerun at 800 runs: day 6 is now 0%, and the
  other looks are unchanged.
- Caveat: 7-day switchback is slightly conservative, with end-only FPR ~3%
  (vs 5%), likely because the SE is per city-day rather than per city-week.
  Safe direction; recheck in Saturday's audit.

**In progress**
- Nothing mid-flight; branch `stats-thursday` is ready for review and merge.

**Tests**: 338 passing locally (full suite on `39f4294`, ~6 min); ruff clean.
CI on `39f4294` (newest commit): green (ruff + pytest).

**Decisions made** (and why)
- The benchmark answer key grades what a good statistician concludes, never
  internal module choices.
- Plan 3–5 held-out scenarios after the freeze, reported separately in the
  README.
- Peeking is framed as "stopping early when it looks good", not "looking".
  Card wording is drafted; I'll implement it Friday.

**Questions for you / blocked on**
- Default red-team attacks are very aggressive (~7,608% bias) and now land as
  "couldn't score" under the 300% cap. Should you tone down the default
  intensities, or should I change the cap?
- OK with my edits to `results_view.py` and the `recommend.py` jargon check?
- Is the benchmark comparison (power calculator / plain LLM / ours,
  wrong-decision rate) still on your Friday list? The answer key is signed
  off.
- Could the intake peeking question become "How often will you check, and
  would you stop early if it looked good?"

**Start here next shift**
- Stats lead: wording batch (peeking card + label, geo carryover "doesn't
  apply", SRM card follows the risk rating), then CUPED, then the golden
  rerun S1–S5.
- Eng lead: review and merge the `stats-thursday` PR, then reboot the app.

---

## 2026-12-17 · Eng lead · results mockups, risk ratings, geo live

**Done** (all merged to `main`, pushed at `a0b0450`; CI green; 307 passing locally, ruff clean)
- **Results page reworked to the mockups** (`docs/mockups/final-product-red-team.png`
  for the full page, `docs/mockups/crash-test-breakeven.png` for the crash-test
  section; `crash-test-accessible.png` ignored):
  - Question summary line + 5-step bar (Understand, Plan, Simulate, Recommend,
    Red team). The chat-transcript column is gone.
  - Structured recommendation card: title with small print, why sentence with
    bold numbers, catch-rate sentence, Do bullets, Check before trusting
    results. Recommend returns structured JSON with a jargon check and a
    plain fallback.
  - Collapsed **Crash test** rendered from `summary.py` (break-even grid:
    Works / Never breaks / Breaks past X + Fix / Breaks at the smallest
    amount), two-line row labels, column subtitles from intake risk ratings
    ("<why> · likely HIGH for you"), peeking and SRM as guardrail cards,
    three-card legend. `matrix.py` removed.
  - **Red team card** under the crash test: "N invented · M passed · K broke
    the recommended design", damage in plain words, rejected greyed, Nexus
    stage timing box; technical details collapsed.
  - Collapsed **Show the math**: plan rationale, settings, raw grid, sweeps,
    block-length table, full routing log.
  - **Download pre-registration** button (markdown).
- **Intake risk ratings** (`457c45b`): intake infers none/low/medium/high + a
  short plain why for spillover, peeking, carryover, srm. Agent-only notes,
  never asked of the user, default low. Live-checked on S1, S2, S7.
- **Switchback guard** (`a0b0450`): Plan validation and the fallback drop
  switchback when interference is shared account or social ties, or when
  there are more than 50 groups. Found live on S5: switchback at 1,200
  regions never finished (33,600 rows x 1,200 region dummies); user-level
  and geo are fast at the same size.
- **Geo verified live** (S5, ~2 min): intake 3 turns -> Plan user_level +
  geo -> "Assign whole companies, not individual users (cluster test)";
  crash test shows Split people breaks past 20% leak vs Split whole
  companies never breaks (65/100 power).
- **S1 live on the new page**: recommendation card, crash test (Split people
  breaks at typical levels ~27% low; Take turns by city never breaks
  spillover, breaks past 25% carryover), peeking/SRM cards. Red team live:
  5 invented, 5 passed, 2 broke; Nexus timing box total 125.7 s.
- **Stats lead's PR #6 merged** (`ce497cc`): real geo, noise-aware pass
  limits, `summary.py`, plain-language/red-team/todo docs, mockups.
  Contract change approved (`sd_estimate` column). `GEO_GATED_NOTE` deleted;
  red-team sandbox `resource` import is optional (Windows).
- **Deployed check** (`docs/deployed-check-2026-12-17.md`): Cloud is up,
  S1 ~185 s, S2 ~52 s, S1/S2/S5 correct. **Reboot the app from Manage app
  after every push** — the hot update keeps the old package modules loaded.
- **Speed**: the stats lead's thread-fighting tip was checked; `_env.py`
  already sets BLAS threads to 1 in workers. No change needed (S1 local:
  grid 21.5 s, sweeps 91.5 s, block sweep 6.5 s).
- Live red team harness kept in `scripts/live_redteam_harness.py`.

**In progress**
- Nothing mid-flight. Both agent sessions idle, worktrees cleaned up.
- Known bug to fix later (Marc): the intake confirm card can appear while the
  model still wants a turn to clarify something. `app_ui.py` shows the card
  when `intake.complete() and not intake.conflicts` (all required fields
  present), ignoring the model's `ready` flag and its question in the reply.

**Tests**: CI green on `a0b0450`; 307 passing locally. Deployed app: S1, S2,
S5 pass on the new code (pre-mockup page); S3, S4 not run; the new page has
not been run on Cloud yet.

**Decisions made** (and why)
- `summary.py` replaces `matrix.py` for the crash test (one grid only; it
  matches the break-even mockup).
- Intake risk ratings are agent-only notes; default "low" when facts are
  silent.
- Switchback is limited to <= 50 groups and not used for shared-account or
  social-ties tests.

**Questions for you / blocked on**
- `summary.py` wording (stats lead): geo carryover cell says "Can't run with
  your setup" though carryover does not apply to geo; the SRM card is still
  the generic old-phones/160% text even when the rating is low.
- Red team: breaking attacks say "no fix suggested yet" (re-tune step not
  built); default attack intensities are aggressive (~7608% bias) though
  verdicts are right.
- CUPED is still a placeholder (S9 expects it).
- Open for Marc: per-transaction baseline period; cap on `n_users`.
- Benchmark rules vs decisions (I2/P3, always include user_level, S6) still
  with stats lead; benchmark answer key labels pending sign-off.

**Start here next shift**
- Reboot the Cloud app from Manage app, then run S1 on the new page and
  golden S3-S5 on the deployed app; record pass/fail.
- Read `docs/deployed-check-2026-12-17.md`.
- Biggest remaining feature gaps: red team fix suggestions and CUPED.

---

## 2026-12-17 · Stats lead · ~1.5 h (late shift) (branch `stats-tuesday`)

**Done**
- Cluster guard: switchback returns NaN + note when `n_regions < 2`; geo when `n_regions < 4`.
- Noise-aware pass limits: `validation.pass_limits(n_runs, sd_estimate, true_effect)`.
  FPR/coverage limits widen with fewer runs (2 Monte Carlo SE); bias limit = 5% + 3 MC SE.
  Sweeps and the summary use it, so 200-run sweeps stop flagging fake "breaks".
  `sweep_block_days` catches the design's ValueError too (NaN rows + note, `best=None`
  when nothing can run).
- `summary.py`: `crash_test_summary(grid, sweeps, n_runs, *, best_block_days=None,
  block_sweep=None)` gives one plain-language ✅/⚠️/❌ verdict per design × problem
  (none / spillover / carryover), and `guardrails(spec, sweeps, n_runs, design=None)`
  gives the peeking and SRM cards with their fixes. This is the stats side of the
  accessible results page (mockups in `docs/mockups/`).
- **Geo design is real** (`designs/geo.py`, registered in `designs/__init__.py` and
  `REAL_DESIGNS`): cluster-level analysis, Welch delta-method SE, t with (clusters − 2) df.
  Validation passes at 500 runs (bias −1.9%, FPR 5%, coverage 94%). Power at app defaults
  is ~5% (20 regions, 200 runs), the expected precision loss.
- `geo.estimate` rewritten in NumPy (was pandas groupby): identical results to 1e-12;
  geo none 9.5 → 4.3 ms per experiment, geo peeking ~55 → 11 ms. Geo is now ~5× faster
  than user_level.
- Merged `main` into `stats-tuesday` (Thu 1 PM) to clear PR #6's conflicts.
  sweeps.py: kept all your changes (grid-row reuse, skip_keys, pooled block
  sweep, noisy_at labels) and plugged my noise-aware break rule (pass_limits +
  sd_estimate) and the ValueError -> note handling into them, including the
  pooled `_block_row` worker.
- app_ui.py: took your new page as-is and re-applied my sweep caption. One fix:
  the block-length table now selects its 5 display columns before renaming
  (sweep_block_days returns 8 columns now, which crashed the rename).
- Geo is now real, so I updated 9 of your test assertions that expected geo to
  be gated out (test_plan.py x2, test_intake.py x6, test_app.py x1). Only the
  geo expectations changed; no source files. Plan now offers geo wherever there
  are clusters (shared accounts, shared supply, schools, locations), not for
  friend groups. Please check you agree.
- Geo refuses with fewer than 4 regions (returns a note), so small-cluster
  cases that Plan offers geo for will show that note instead of numbers.
- `GEO_GATED_NOTE` in intake.py is now unused; delete it whenever you like.
- FYI: redteam_sandbox.py imports `resource`, which doesn't exist on Windows,
  so the red-team tests can't run on my machine (fine on Linux/CI).
- Geo design-effect test + analytic helper (for you): `tests/test_geo_design_effect.py`
  confirms the generator's city-level effect (ANOVA ICC ~0.026 vs analytic 0.0269;
  0 with `CLUSTER_SD=0`) and that Var(geo)/Var(user_level) matches
  1 + (m̄ − 1)·ICC: 7.0 vs 7.6 predicted at 5k users / 20 cities, 65.9 vs 72.0 at
  app defaults (50k / 20), both within ±25% (takes ~22 s). New
  `analytic.geo_design_effect(spec)` returns the analytic design effect (71.8 at
  app defaults, incl. k/(k−1) for the balanced city split); within 10% of the
  empirical value at app defaults. Not wired into the UI.

**Contract changes, need your OK**
- New optional column `sd_estimate` in `run_simulation` results and sweep rows
  (used for the noise-aware bias limit); sweep rows also carry `true_effect` and `note`.
  `docs/interface-contract.md` updated.
- Geo cells now use the real engine (no more placeholder numbers).

**For you: one speed fix in the parallel pool (your code)**
- Reported per-cell times are ~3× worse than the real work because each worker also
  starts its own math threads and they fight for the CPU. Set these in each spawned
  worker (or before the pool starts): `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1`,
  `OPENBLAS_NUM_THREADS=1`, or cap workers at the number of physical cores.
  Expected: ~2–3× faster wall time.


**Tests**: 232 passing locally (248 collected; all 16 failures are the
`resource`-import errors in test_redteam.py, and test_redteam_sandbox.py fails to
collect for the same reason); ruff clean; CI: pending.

**Start here next shift** (stats lead)
- Damage score, geo design-effect test, benchmark rule fixes (your 4 conflicts), decide summary.py vs matrix.py.

---

## 2026-12-17 · Eng lead · facts intake, Plan agent, new results page

**Done** (merged to `main`; CI green; 223 passing locally after the red team merge, ruff clean)
- **Intake redesigned** (merge `5de5253`). Facts-only interview:
  `interference`, `target_level`, `n_users`, `n_groups`, `group_label`,
  `group_size` replace `experiment_unit` and the `n_units` / `n_clusters` /
  `units_per_cluster` triple. The model never recommends, ranks or promises a
  design; the targeting question names every level, finest first; a declined
  `interference` is unknown (conservative), never `none`; `n_users` counts
  people, not events, and the model never derives a count; contradictory
  counts raise a conflict; "not sure"/"unknown" answers become declined.
  ADR 0004.
- **Plan agent** (`plan.py`): an LLM picks designs and failure modes from the
  fixed library (`PLAN_FAILURES`, incl. `srm`), and reasons beyond explicit
  mentions. Code validates feasibility only (`user_level` only when
  `target_level=user`; switchback needs >= 2 groups; geo/cuped gated on
  `is_simulated`; `none` always kept), sets `preferred_design` (`user_level`
  when feasible), and falls back to `intake.plan_designs` + `GRID_FAILURES`.
  Plan sets no settings and no sweeps: intensities are swept over the fixed
  `FAILURE_SWEEPS` ranges, and block length is tested (1/2/3/7-day sweep), not
  chosen.
- **Results page**: plain-language Recommendation at the top (Recommend prompt
  now carries rules R0, R3, R4, R7, R8, R10, R11, R12 and a no-jargon style);
  design x failure matrix (`matrix.py`: plain cell text, red/amber/green/grey,
  theme-safe colours); `srm` shown as a full-width bar when Plan chooses it
  (guardrail note otherwise); collapsed "See the math" (plan rationale, sweep
  tables, block-length table). Raw Results table, heatmap and toggle removed.
- **Runtime**: sweep points at the default intensity reuse the grid row; the
  block sweep is pooled and cached. S1 locally 126 s -> 103 s (grid 20 s,
  sweeps 78 s, block sweep 6 s).
- **Docs**: `docs/spec.md`, `README.md`, `docs/interface-contract.md` updated;
  ADR 0004 added. `docs/benchmark-scenarios.md` untouched (partner sign-off
  pending).
- **Red team agent** (merged from `red-team`, commit `d10a741`): a strong
  model proposes ways the recommended design could fail outside the simulated
  failure modes; fast models write each as a plug-in in parallel; code gates
  it (validation + must move results at default intensity), retries with the
  error, scores it against every design and ranks by damage. Level 2
  containment (AST allowlist + isolated subprocess, 60 s timeout). Button-
  triggered on the results page, 5 attacks, 100 runs, no time budget. Plain-
  language summary and Attack / What it tries / Result table; technical
  details collapsed. Live: 49/50 attacks scored across 5 setups x 2 runs
  (10/10 runs ok); S1 UI run 5/5, 78 s, 40k tokens.
- **Deployed-app check** (`docs/deployed-check-2026-12-17.md`): app up, no
  OOM/timeouts. S1 on Cloud recommends switchback 7-day blocks + washout,
  matrix matches local; S2 user_level only; S5 "No runnable design" + geo
  note. Cloud S1 ~185 s total (Plan 47 s, Simulate 31 s, Sweep 87 s, block
  sweep 9 s, Recommend 8 s); S2 ~52 s.
  **After every push to `main`, reboot the app from Manage app** — the hot
  update reruns the thin `app.py` but keeps the old package modules loaded.

**In progress**
- Nothing mid-flight. Open small fixes from the deployed check (not done, low
  priority): Recommend says "your preferred" for the default design; easy
  cases read alarming because Plan adds srm/peeking by default; the no-design
  page has no next step and no routing log; Plan latency depends on the
  served model (47 s vs 5.5 s).

**Tests**: CI green; 223 passing locally. Deployed app on the new `main`:
golden S1 ✓ (switchback, 7-day blocks + washout), S2 ✓ (user_level only),
S5 ✓ (no runnable design + geo note); S3 and S4 not yet run on Cloud.

**Decisions made** (and why)
- Plan is an LLM agent (Marc's call), with code validating feasibility only and
  a deterministic fallback. Nothing is forced into the simulations except the
  no-failure reference column. `srm` is selectable by Plan.
- Intensities are never asked or chosen; they are swept. Block length is
  tested, not chosen.
- Geo and CUPED stay gated out until their real plug-ins land; the plan notes
  when geo fits. S5 (accounts) currently has no runnable design; S8/grocery get
  switchback only.
- Nexus Auto only (no per-call model pinning): no controlled Ultra-fast vs
  standard comparison; timing is observational per served model.
- Red team: Level 2 containment; no time budget (removed); no retune; the
  damage score is a placeholder owned by the stats lead; the "moves results at
  default intensity" check lives in the red team gate (`validation.py`
  untouched).

**Questions for you / blocked on**
- Benchmark rules vs decisions (doc not edited, needs partner sign-off):
  I2/P3 ask how often results will be checked, which conflicts with
  "intensities are never asked"; "always include user_level" conflicts with
  user_level only when assignable per user; S6 expects switchback/geo but
  nothing in the question is interference; S11 SRM is now selectable by Plan.
- Red team: confirm the placeholder damage score contract and the
  moves-results gate (both stats-lead territory).
- Open for Marc: per-transaction baseline period (basket size $38 per
  transaction still defaults to "per week"); hard cap on `n_users` (nothing
  stops a 1M-user run); whether to keep the live red team harness
  (`scripts/live_redteam_harness.py` in the worktree) as evaluation evidence.
- Real geo and CUPED (stats lead); geo turns on automatically once
  `is_simulated("geo", "none")` is True.

**Start here next shift**
- Reboot the app after any push, then run golden S3-S5 in the deployed app and
  record pass/fail (`docs/golden-run-2026-12-16.md` has S1; the deployed check
  has S1/S2/S5 on the new code).
- Read `docs/deployed-check-2026-12-17.md`; the red team section on the results
  page moves when the page is next reworked.
- Stats lead: geo design; look at the four rule conflicts above.

---

## 2026-12-16 · Stats lead · ~5 h · number audit, fixes, benchmark scenarios, plan (branch `stats-tuesday`)

**Done**
- Audited the engine's numbers: `scripts/audit_numbers.py`, full report in
  `docs/audit-2026-12-16.md`. 17 PASS / 0 FAIL after fixes (2 remaining rows
  are geo/cuped placeholders, marked STUB). Headlines: simulated power matches
  the analytic formula (0.2pp at 50k users, 2.3pp at 20k); spillover leaves
  user-level at 71% of the effect and switchback untouched; peeking FPR 11%;
  null FPR 4–5%.
- Fix 1: stub cells no longer divide by zero under `true_effect=0`; bias is
  NaN, mirroring the real engine's guard.
- Fix 2: `sweep_block_days` now returns `(table, best, note)`. When no block
  length is unbiased (the norm: carryover decays geometrically, so 7-day
  blocks still carry ≈ −6pp bias), it recommends the least-biased block plus
  "consider a washout (drop the first day of each block)". The audit rule for
  7-day blocks is |bias| < 10%; the old < 5% expectation was wrong, not the
  engine.
- Fix 3: switchback `assign` raises ValueError when `days < 2 * block_days`
  (fewer than 2 full time blocks → unreliable or degenerate fit; e.g. 1 day,
  or 10 days with 7-day blocks). The check uses the spec, not the data, because
  `validate_failure` passes coarsely binned data (all rows day=0).
  `run_simulation` catches it and returns NaN metrics + the message.
- **Contract change, needs your OK:** `run_simulation` results gained a
  `note` column ("" normally; the refusal reason for impossible specs).
  `docs/interface-contract.md` updated. The sweep's 3-tuple return is a
  separate-layer change, not a `run_simulation` contract change. (Added
  2026-12-17, also pending OK: `sd_estimate` — SD of the per-run estimates —
  on grid and sweep rows; `pass_limits(n_runs, sd_estimate, true_effect)`
  widens the bias limit by 3 Monte Carlo standard errors so a noisy low-power
  design like geo is not flagged as a break.)
- Benchmark: `docs/benchmark-scenarios.md`, 17 scenarios (S1–S5 golden), each
  with expected spec, design and main risk. Includes traps: user asks for the
  wrong design, wrong metric, unit mismatch, hidden carryover, missing info.
- **Prompt rules per step** at the bottom of that file: Intake (I1–I3),
  Plan (P1–P5), Recommend (R0–R12). Please paste each block into its prompt.
  P1–P4 matter: they make Plan add spillover/carryover/peeking/SRM to the grid,
  otherwise Recommend has no numbers to explain. R0 = base the design on the
  simulation numbers; when a rule disagrees, say which assumption flips it.
- Tests: +4 (null-effect stubs don't crash; days=1 returns the note; assign
  guard raises; days=10 / block_days=7 is refused). Block-sweep test updated:
  it compares endpoints (1-day most biased, 7-day least, < 10pp) because at
  150 runs the 2d/3d pair is within Monte Carlo noise; the 500-run audit
  enforces the full trend and passes.
- Ran golden S2 in the deployed app and graded it: right design (user_level)
  for the wrong reasons. It picked it because switchback showed garbage with
  1 cluster (+111% bias), called spillover the main risk (expected: none), and
  never quoted power (84%). Fixes are in the plan.
- Plan through Sunday, split by person: `docs/todo-eng-lead.md` (yours).
- Accessible results page: mockups in `docs/mockups/`, wording and ✅/⚠️/❌
  rules in `docs/plain-language.md`.
- Red team one-page spec: `docs/red-team-spec.md`.

**In progress**
- Nothing mid-flight.

**Tests**: full suite 97 passing locally (4:21) + the new days=10 guard test.
CI on `stats-tuesday`: pending (pushed at 12:30 AM; please check). Flaky:
`test_confirm_moves_to_results_with_read_only_transcript` sits at the 30 s
AppTest timeout and flips with machine load (also fails on a clean checkout of
the previous commit). Pre-existing, not from today's fixes.

**Decisions made** (and why)
- Keep the gradually-fading carryover model: more realistic, and "longer blocks
  help but don't fully fix it → washout" is a good demo story.
- Intake also captures `shared_resource` and `cluster_type` (rule I3); like the
  other intake fields, they're agent-only (Intake → Plan → Recommend), not
  contract keys.
- Results must be readable by non-experts (even I got lost in the heatmap):
  answer first, plain-language ✅/⚠️/❌ grid, technical tables under
  "Show the math".
- Main crash-test view = break-even ("how much can go wrong before each design
  breaks?") instead of results at assumed strengths. The 30% leak / 7 looks /
  0.5 carryover defaults were illustrative, not data-based.
- Peeking and SRM leave the grid and become guardrail cards with their fixes:
  they affect every design the same way, so they don't help choose one.
- Every ⚠️ must show its fix (e.g. "switch every 7 days, skip day 1 → ✅").

**Questions for you / blocked on**
- OK with the new `note` column in `run_simulation` results? The UI should show
  it when a cell's metrics are NaN.
- App-test timeout: fewer runs (`EFS_APP_RUNS`), a higher AppTest timeout, or
  drop `srm`/`novelty` from the app grid? I'd drop SRM (we agreed it's a
  guardrails note, not a grid cell).
- OK with the red team handshake in `docs/red-team-spec.md`?
  `gate(module_source)` → ok/error and `score(module, spec, designs)` → damage
  rows (both mine). If we agree tonight, we both build Friday in parallel.
- Does the plan in `docs/todo-eng-lead.md` fit your hours? Push back on
  anything that doesn't; the results-page redesign is the biggest new item.

**Start here next shift** (eng lead)
- Merge `stats-tuesday`, then the Streamlit resource fixes, then paste the
  prompt rules. Full order in `docs/todo-eng-lead.md`.

**Start here next shift** (stats lead)
- Two quick engine fixes (switchback/geo need ≥ 2 clusters; sweep limits scale
  with the number of runs), break-even summary, then geo/cluster design with
  small-sample correction + design-effect test (1 + (m − 1) × ICC).

---

## 2026-12-16 · Eng lead · MVP live + golden question 1

**Done** (merged to `main`, PR #3 + follow-up `c92ef5b`)
- Merged `stats-tuesday` (audit, three engine fixes, benchmark scenarios) into
  `wed-audit-benchmarks`; contract change approved: `note` column on
  `run_simulation` results. Merged the branch to `main` after CI green.
- App UI test timeout fixed: `EFS_APP_RUNS=10` in `tests/test_app.py` and
  AppTest timeout 60 s (the results-grid test was at ~30 s with 25 runs and
  flipped with load; now ~3 s). Suite: 101 passing, ruff clean.
- **Deployed** on Streamlit Community Cloud:
  https://experiment-flight-simulator-5thoacuuva7xghccgczbz3.streamlit.app/
  Repo `marcwitasee/experiment-flight-simulator`, branch `main`, file `app.py`,
  Python 3.11 (dashboard default was 3.14), `FIREWORKS_API_KEY` in app secrets.
- First deployed run crashed with "Oh no. Error running app" and no traceback:
  the simulation pool spawned one worker per CPU (8 cells), each re-imports
  app.py + Streamlit (~140 MB), and the ~1 GB app container OOM-killed the
  server. Fix `c92ef5b`: worker count is now capped by free cgroup memory
  (`WORKER_MEMORY_MB = 200`); 3 workers on the cloud box. Rebooted the app.
- Ran golden question 1 (S1) in the deployed app. Result and numbers:
  `docs/golden-run-2026-12-16.md`. Summary: heatmap renders, simulation 50.1 s,
  6-step routing log 61.85 s end to end; numbers match the expected values.
  Two findings: (1) intake put the 80 time windows into `n_units` instead of
  50,000 customers (fields were corrected on the confirm card before running);
  (2) Recommend picked user_level over the expected switchback because the app
  runs switchback with 1-day blocks and carryover bias is −34.6%.
- Tick-off: Mon, Tue, Wed milestones in `docs/build-plan.md`.

**Tests**: CI green on `main` (`c92ef5b`); 101 passing locally. Golden question
1 in the deployed app: ran, heatmap rendered, ~62 s end to end (slightly over
the 60 s target).

**Questions for you / blocked on**
- S1 intake extraction: the model recorded the number of time windows as
  `n_units`. Should the intake prompt clamp `n_units` to the customer count
  when the unit is `window`/`region` (like TC2's region-count bug)?
- S1 recommendation: with `block_days = 1` the app's switchback cell has
  −34.6% carryover bias, so Recommend pushes back on switchback. Wire
  `sweeps.sweep_block_days` (7-day blocks) into the app grid, or keep the
  pushback and relabel S1's expected design?
- Cloud runtime: simulation is 50 s on 3 memory-capped workers. Options:
  lower the deployed default runs (e.g. 150), or accept ~62 s for now.

**Start here next shift**
- Run golden S2–S5 in the deployed app and record pass/fail in
  `docs/golden-run-2026-12-16.md`; then start the Thu stats-lead items
  (geo design) and eng-lead items (Plan step, benchmark scorer, red team).

---

## 2026-12-15 · Stats lead · ~4 h

**Done** (branch `stats-tuesday`)
- Speed-up: the engine now draws one Poisson total per unit (or per cluster × day for switchback) instead of one per unit-day — identical statistics, ~15× faster (~10 ms per simulated experiment at 50k users). Designs/failures declare `GRAIN` and `time_edges` so the engine picks the coarsest data it can. Switchback's regression is plain numpy (matches statsmodels HC1 exactly).
- Stub swapped: `run_simulation` runs the real engine for every cell that has plug-ins; other cells (geo, cuped, novelty) still return the stub's placeholder numbers. New helper `is_simulated(design, failure)` → True/False so the UI can mark placeholder cells.
- Failure plug-ins: `failures/spillover.py`, `srm.py`, `peeking.py`, `carryover.py`. At 50k users: spillover → user-level bias −29%, switchback unaffected; SRM → +160% bias, 100% false positives (both designs); peeking (7 checks) → 12–14% false positives; carryover → switchback bias −31% with 1-day blocks.
- `sweeps.py`: `sweep_block_days(spec)` tries 1, 2, 3, 7-day switchback blocks under carryover and recommends the shortest unbiased one (7 days at carryover 0.5). Sits on top of `run_simulation`, no contract change.
- `analytic.py` + test: simulated user-level power matches the textbook formula (e.g. 61% vs 64% at 20k users, 94% vs 96% at 50k; the formula ignores the slightly larger variance in treatment).
- Merged your latest `main` into `stats-tuesday`: baseline is per day now, so I removed the `/7` in `data.py` and `analytic.py` and set `test_contract.py` to `0.8 / 7.0`.

**Tests**: all passing locally. CI on `stats-tuesday`: check.

**Decisions made** (and why)
- SRM uses the worst case: the least active treated users disappear. Shows that a 5% loss can fake a win bigger than the real effect.
- Peeking default is 7 checks (`peek_daily: 7` in `intake.py`, was 28): daily checks made the grid ~4× slower; users can still choose daily.
- SRM stays as a module but should leave the results grid: it shows 100% false positives for every design and says nothing about design choice. Show it as a "guardrails" note under the recommendation instead.
- Contract tests: determinism test ignores `runtime_s` (measured time varies) and uses small `n_runs` so CI stays fast.
- App tests now use fewer runs: the real engine is slower than the stub, so the full-grid app tests timed out at 30 s.

**Answers to your 5 questions**
1. Switchback grain: days for the demo; 2-hour windows go on next steps.
2. Failure sweep: separate layer on top (like `sweeps.py`), no contract change. Break-even = first setting where bias > 5%, false positives > 7%, or coverage < 93%.
3. `calibrate(df)` returns only the spec; raw rows are discarded. Yes.
4. Demo 2: account = `cluster_id` → geo/cluster design.
5. UI: show carryover (now real), hide novelty (cut).

**Answers to your newer questions**
- Intake fields in the spec: no new contract keys needed. Map `n_units` → `n_users` and `n_clusters` → `n_regions`; `business_type`, `metric_unit` and `experiment_unit` only feed the Recommend step.
- Validation signatures fix in `interface-contract.md`: OK, approved.

**Questions for you / blocked on**
- **Speed:** the app now runs every failure mode, so a full run takes 3+ min (peeking cells ~50 s each; novelty is still a placeholder). Can you run cells in parallel and/or lower the default runs? Target is 30 s. Dropping `srm` (→ guardrails note) and `novelty` (cut) from the grid also helps.
- Peeking input: a dropdown (weekly / twice a week / every other day / daily) would be clearer than "number of looks"; the intake could ask "How often will you check the results?"
- Mark placeholder cells with `is_simulated` until geo and CUPED exist (Thu–Fri).
- Baseline is per day now: can you check app labels and the README don't still say "per week"?
- Daily challenge for Dec 15: did either of us post it?

**Start here next shift** (stats lead)
- Wednesday plan: audit numbers, write the 15–20 benchmark scenarios (5 golden).

---

## 2026-12-15 · Eng lead · full-field intake + baseline period conversion

**Done**
- Every confirm-card field is now asked for in the intake chat: made
  `metric_type`, `baseline_period`, `n_clusters`, `units_per_cluster`, and
  `duration_days` required too (declined fields still fall back to defaults).
- Baseline is collected as a value plus a period (`day`, `week`, `two_weeks`,
  `month`, `year` = 1/7/14/30/365 days). `to_daily(value, period_days,
  metric_type)` converts count/amount linearly and binary geometrically
  (`1 - (1 - value) ** (1 / period_days)`); rejects non-positive periods and
  binary values outside 0–1. Binary baselines are stored as shares (10% -> 0.10).
- `spec["baseline"]` is now per unit per day: `data.py` uses it directly (no
  `/7`), `validation.py` uses 0.8/7 to keep the same validation distribution,
  and `docs/interface-contract.md` notes the unit. The confirm card and results
  show the converted test-length number, e.g. "10.0% per month means about
  7.1% over your 21-day test".
- Also fixed: Recommend fallback was caused by `max_tokens=700` truncating the
  JSON; raised to 1500, tightened the prompt, and the fallback reason now shows
  under the recommendation.
- Tests: 75 passing locally; live smoke test confirmed the chat asks for the
  new fields and extracts baseline period/binary share correctly.

**In progress** (branch, what is left)
- Nothing mid-flight on `main`.

**Questions for you / blocked on**
- Contract question from the entry below still open: should the other intake
  fields (business_type, metric_unit, experiment_unit, n_units, n_clusters,
  units_per_cluster) be added to the simulation spec? `baseline` unit changed
  to per-day per the teammate's suggestion and is noted in the contract file.
- **Contract doc fix, needs your OK:** the validation signatures in
  `docs/interface-contract.md` now match `validation.py`. They are
  `validate_design(design, spec=None, n_runs=500, seed=42)` and
  `validate_failure(failure, design, spec=None, seed=42)`. The doc had
  `validate_failure(failure, spec, n_runs=200, seed=42)`, but the function
  needs a design to assign treatment and runs no Monte Carlo. The
  `INTENSITY_KEY` rule is also written into the contract now. No code changed.
- ADR 0003 (`docs/decisions/0003-model-led-intake.md`) records the model-led
  intake, the hosted key, and the removal of the manual fallback. ADR 0002 is
  marked superseded.

---

## 2026-12-15 · Eng lead · LLM-driven intake + richer schema

**Done**
- Intake is now LLM-driven (hybrid architecture): one model call per turn
  returns updated fields, conflicts, reply, and a ready flag; plain code still
  validates/coerces values, tracks pending/declined fields, labels defaults,
  and gates the confirm card. The template question picker is gone.
- Schema extended: `business_type`, `metric_unit`, `metric_type`,
  `experiment_unit`, `n_units`, `n_clusters`, `units_per_cluster`.
  `known_risks` removed from intake — every submission now runs **all**
  failure modes (`FAILURES`).
- Contradictions are surfaced as `conflicts` and shown as warnings; a
  conflicting field is not overwritten until the user resolves it (live-tested:
  metric switched from sales revenue to orders → both metric and baseline
  flagged and the assistant asked which to use).
- Count baselines are normalized to per-unit-per-week when building the sim
  spec (`metric_type` passed through as the existing contract key); binary /
  amount baselines stay as stated and the confirm card notes the engine's MVP
  is count-only.
- Recommend step now receives `experiment_context` (business type, metric and
  unit, randomization unit, unit counts).
- Tests: 66 passing locally (added intake schema/conflict/normalization tests
  and AppTest coverage for the conflict warning and all-failures run). Live
  smoke test of the new intake turn succeeded.

**In progress** (branch, what is left)
- Nothing mid-flight on `main`.

**Questions for you / blocked on**
- **Should the new intake fields be added to the simulation spec / interface
  contract?** `business_type`, `metric_unit`, `experiment_unit`, `n_units`,
  `n_clusters`, `units_per_cluster` currently live in intake data and the
  Recommend context only; the only new spec key is `metric_type`, which was
  already approved. Adding the rest would be a contract change.
- **Experiment-unit fields** (`n_units`, `n_clusters`, `units_per_cluster`)
  are a first pass — to be reviewed with the teammate.

**Start here next shift**
- Review the contract question above, then check the intake flow in the app.

---

## 2026-12-15 · Eng lead · contract sign-off

**Done**
- Merged `stats-engine` into `main` (fast-forward), pushed, deleted the branch.
- Approved the plug-in signatures, the `cluster_id` / `unit_id` rename, and the
  new spec keys `block_days` and `metric_type`. `docs/interface-contract.md`
  updated: signatures marked approved, both keys added to the spec keys list,
  rename noted.
- Agent step 4 (Recommend) built: `recommend.py` calls Nexus Auto as the
  `Recommend` step (logged in `RoutingLog`), validates the model's JSON, and
  falls back to a deterministic recommendation without a key. Wired into
  `app.py` with per-run caching; 9 offline tests. Verified live in the local
  app (Nexus served `deepseek-v4p1-flash-1214-ultrafast`, 2.1 s, 1500 tokens).
  Note: that is an ultra-fast model, while the spec asks for a stronger one —
  pinning a model for step 4 is still open.
- Agent step 1 (intake) closed out. Live chat smoke test in the local app:
  question → extraction → one follow-up question → confirm card → run →
  recommendation pushed back on the preferred `user_level` design; Parse calls
  logged in the routing log. Added tests that `to_simulation_spec` always
  returns every required contract spec key, including when all values are
  defaulted.
- Intake chat fixes after live testing: Parse now requests JSON mode
  (`response_format={"type": "json_object"}`) and retries once if the model
  replies in prose — some Nexus routes ignored the JSON-only prompt, which
  surfaced as "I couldn't turn that into settings". Removed the 4-question cap:
  the interview continues until every required field is filled or the user says
  they cannot provide it, then says it will fall back to defaults. Spec, README,
  build plan, and ADR 0002 updated to match.

**In progress** (branch, what is left)
- Nothing mid-flight on `main`.

**Tests**: 53 passing locally on `main` (37 + 9 + 2 + 5 new); CI on `main`: check. Golden question 1: not run (nothing deployed; golden set due Wed). Intake chat and Recommend both verified live in the local app.

**Decisions made** (and why)
- Plug-in signatures approved as written in `docs/interface-contract.md`
  (design = `assign` + `estimate`; failure = `apply` + optional `looks`;
  validation = `validate_design` / `validate_failure`).
- Column rename approved: `region_id` → `cluster_id`, `user_id` → `unit_id`.
- Spec keys approved: `block_days` (optional, default 1) and `metric_type`
  (optional: `count` | `binary` | `amount`; MVP stays `count` only).
- FPR pass band updated to 3–7% across `docs/spec.md`, `docs/build-plan.md`,
  `README.md`, and `docs/interface-contract.md` to match `validation.py`.
- Accepted the stats lead's request not to swap the stub on Tuesday: she speeds
  up the engine and swaps the stub herself.

**Questions for you / blocked on**
- **Switchback time grain:** `docs/spec.md` says region × **2-hour** windows,
  but the implementation runs on **days** (`block_days=1` = 1-day blocks). Is
  day-level granularity OK for the demo, or do we need 2-hour windows?
- **Swept failure settings** (still open from yesterday): should the sweep
  extend `run_simulation` (contract change) or sit on top as a separate sweep
  orchestrator? And how is "break-even" defined — first knob where bias > 5% or
  FPR > 6%?
- **CSV calibration** (still open from yesterday): confirm `calibrate(df)`
  returns only the spec and the raw rows are discarded.
- **Demo 2** (still open from yesterday): "account" is the randomization unit —
  map it to the geo / cluster design?
- **Novelty and carryover** (still open from yesterday): keep them selectable
  in the UI or hide them?

**Start here next shift** (stats lead)
- Speed-up, then swap the stub, then Tuesday's failure modes — as in your note.

---

## 2026-12-14 · Stats lead · ~1.5 h (late shift)

**Done** (all on branch `stats-engine`, not merged)
- Plug-in signatures proposed in `docs/interface-contract.md` (design = `assign` + `estimate`; failure = `apply` + optional `looks`).
- `data.py`: synthetic data generator (orders per user per day, Poisson; users and clusters differ; weekly pattern).
- `designs/user_level.py` and `designs/switchback.py` (region × day cells, regression with region and day effects).
- `engine.py` (Monte Carlo core) and `validation.py` (`validate_design`, `validate_failure`).
- `tests/test_designs.py`: both designs pass validation (bias, coverage, false positives).

**In progress** (branch, what is left)
- Nothing mid-flight. Stub NOT swapped yet (see blocker below).

**Tests**: 37 passing locally (your 30 + 7 new). CI on `stats-engine`: check. Golden question 1: not run (nothing deployed).

**Decisions made** (and why)
- Data columns renamed by role: `region_id` → `cluster_id`, `user_id` → `unit_id`, so the SaaS team-seats scenario (accounts) fits the same code.
- False-positive pass band is 3–7%, not 4–6%: with 500 runs the noise alone is about ±1 point, so 4–6% would fail a correct design ~30% of the time.
- Every failure module must name its strength setting, e.g. `INTENSITY_KEY = "spillover_leak"`, so validation can switch it off and check it does nothing. The red team agent's prompt needs this rule.
- Switchback accepts an optional new spec key `block_days` (default 1). After carryover exists, the engine will try 1, 2, 3 and 7 days and recommend the shortest unbiased one.
- Later in the week: a `metric_type` spec key (count | binary | amount); MVP stays count only.

**Questions for you / blocked on**
- **Please don't swap the stub on Tuesday.** The engine is correct but too slow at 50k users (~2.5 min per cell, ~15 min for the default grid; the contract tests would take ~1 h). I'll speed it up first thing tomorrow and do the swap myself.
- OK with the plug-in signatures and the `cluster_id` / `unit_id` rename?
- OK with the new spec keys `block_days` and (later) `metric_type`?
- Can you review and merge `stats-engine` once CI is green?

**Start here next shift** (stats lead)
- Speed-up (sum Poisson draws per unit / per region-block), then swap the stub, then Tuesday's failure modes.

---

## 2026-12-15 · Eng lead · spec sync

**Done**
- New spec (Dec 13 version) synced to `docs/spec.md`; the new build plan was
  byte-identical to the existing one, so no change there. Root duplicates
  removed.
- README pitch and agent flow updated to the interference-first framing.

**In progress** (branch, what is left)
- Nothing code-side; assessing gaps the new spec introduces (see below).

**Tests**: unchanged — CI green, 30 passing. Nothing deployed yet.

**Decisions made** (and why)
- `docs/spec.md` is the canonical spec; root copies removed to prevent drift.

**Questions for you / blocked on**
- **Swept failure settings** are new and not built. Each knob should run over
  a range and the output become the break-even threshold where a design stops
  being right. Does that extend `run_simulation` (contract change) or sit on
  top as a sweep orchestrator? And how is "break-even" defined — first knob
  where bias > 5% or FPR > 6%?
- **CSV calibration** (`calibrate(df)` over date, region_id, user_id, metric)
  is now in scope. Confirm it returns only the spec and the raw rows are
  discarded.
- **Demo 2** needs an account randomization unit. Map "account" to the geo /
  cluster design?
- Novelty and carryover are now "next step (red team covers it)". Keep them
  selectable in the UI or hide them?

**Start here next shift**
- Review the new spec against `docs/spec.md`, answer the four questions, then
  propose the sweep interface before the engine work starts.

---

## 2026-12-14 · Eng lead · ~2.5 h

**Done**
- Public repo at github.com/marcwitasee/experiment-flight-simulator, `main`
  protected by CI: pytest + ruff on every push, both green.
- `pyproject.toml` (Python ≥3.11, NumPy/pandas/statsmodels/Streamlit/openai;
  dev extras pytest, pytest-cov, ruff). `src/` layout.
- `run_simulation` **stub** in the exact contract shape: deterministic fake
  rows, validated design/failure names, failure modes move in the expected
  direction. The real engine replaces only the body.
- Streamlit skeleton: sidebar form, designs × failures heatmap with a
  bias / false-positive toggle, results table, recommendation, routing log.
  Dashboard now renders only after an explicit run.
- `RoutingLog` wrapper: times each step, captures prompt/completion/total
  tokens from either naming convention, logs failures and re-raises.
- Nexus Auto client (`nexus.py`): OpenAI-compatible endpoint, model `"auto"`,
  key from `FIREWORKS_API_KEY` or gitignored `.env`. Records the **served**
  model per call — the kickoff open question is resolved.
- LLM intake chat (Parse step): fixed JSON schema, plain-code validation,
  missing-field tracking, ≤4 template questions, confirm card with editable
  defaults; manual sidebar fallback when no key. Live-tested against Nexus:
  Parse routed to `deepseek-v4p1-flash-1017-ultrafast` in 1.8 s, 627 tokens,
  extracted every field correctly except the one it then asked about.
- Docs: spec, build plan, interface contract, ADRs 0001–0002.

**In progress** (branch, what is left)
- Nothing mid-flight. Next candidates: Recommend step (LLM writes the
  recommendation from the results table), Plan step (LLM picks designs and
  failure modes), deployment prep.

**Tests**: CI green on `main`. 30 passing locally: 6 contract, 6 routing,
18 intake/nexus (all offline, fake client). Golden question 1 end-to-end in a
deployed app: **not run yet — nothing is deployed**.

**Decisions made** (and why)
- Interface contract unchanged; stub swaps out behind it.
- LLM extracts into a fixed schema; plain code validates and picks questions
  (build plan's rule — the model never invents schema or estimators).
- Nexus Auto called through the OpenAI SDK; `response.model` feeds the
  routing log. See `docs/decisions/0002-nexus-auto.md`.
- Manual sidebar stays as the offline fallback, so demos and CI never depend
  on a live API.
- Deployment key model (hosted key vs user-provided) **deferred** — revisit
  before deploy. Note: deployed Streamlit apps read `st.secrets`, which
  `find_api_key()` does not check yet; it reads env and `.env` only.

**Questions for you / blocked on**
- Agree with the intake fields and defaults (baseline 0.8, effect 3%,
  traffic 50k, duration 28)? They came from the spec, but you own them.
- The contract says every design and failure mode is a plug-in with a fixed
  signature, but those per-module signatures aren't written down yet. Can you
  propose them before building the real engine?
- The stub's fake magnitudes (70% of effect surviving spillover, peeking FPR
  ~0.19) are placeholders — replace with whatever the real engine produces.
- Recommend step or Plan step next? My vote is Recommend (Tuesday's plan).

**Start here next shift**
- Read `docs/interface-contract.md`, then propose the plug-in signatures for
  designs and failure modes so the engine can slot in behind the contract.
- Replace the stub body with the real engine and run `pytest` — the contract
  tests should stay green without edits.

---

## Template

```markdown
## <date> · <Stats lead | Eng lead> · <hours worked>

**Done**
-

**In progress** (branch, what is left)
-

**Tests**: CI green? Golden question 1 OK? Anything skipped?

**Decisions made** (and why)
-

**Questions for you / blocked on**
-

**Start here next shift**
-
```
