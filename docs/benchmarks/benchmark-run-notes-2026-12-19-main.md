# Benchmark run notes — 2026-12-19 — `main` @ `8e99cdf`

Arm (c) rerun on all 17 scenarios after the stats-friday/saturday merges and
the UI work. Arms (a) and (b) are reused from the cuped-gated run. Report:
`docs/benchmarks/benchmark-comparison-2026-12-19-main.md`; raw JSON alongside; console
log: `docs/benchmarks/benchmark-run-log-2026-12-19-main.txt`. Started 21:14:58 UTC,
~26 min wall, 131 Nexus calls, 690k tokens, no errors, no LLM fallbacks.

## Headline

| Arm | Right design | Main risk flagged | Wrong decisions |
| --- | --- | --- | --- |
| (a) power calculator + user_level | 9/17 (53%) | 2/14 | 14/17 (82%) |
| (b) plain LLM | 11/17 (65%) | 12/14 | 7/17 (41%) |
| (c) ours — this run | **12/17 (71%)** | 8/14 (57%) | **8/17 (47%)** |
| (c) ours — cuped-gated run | 9/17 (53%) | 11/14 (79%) | 10/17 (59%) |

- Ours now picks the right design most often of the three arms. Gains: S4,
  S13 (no longer switchback on easy user-level cases) and S9 (CUPED now shows
  a real power gain: 73.5% vs 67%).
- The wrong-decision gap to the plain LLM (47% vs 41%) is now driven by
  missed main risks, not designs: risk flagged dropped to 8/14 (lost S8, S12,
  S17; S5 and S16 still missed).
- Golden S1–S5: 5/5 right design (S5 still misses naming spillover).
- Speed: median 83 s per scenario (29 s S5 → 235 s S13 at 200k users);
  median 23 s of LLM time, 41k tokens. Served models: deepseek-v4p1-flash-
  1214-ultrafast, glm-5p3.

## What's working

- **Per-period customer counts (2221d7d):** S8 now keeps "300 customers a day"
  with basis `day` instead of the 50,000 fallback.
- **CUPED gating and realism:** CUPED chosen only on S9 (pre-period data
  stated); never chosen for SRM (S11 keeps the eligible-users fix).
- **Wording-only reviewer:** no design disagreements; passed S2 outright; on
  S12 it caught a real number error in the first draft ("within about 2%"
  vs the block sweep's 7% low).
- **Intake:** caught the S8 units mismatch ($15 per customer vs revenue per
  restaurant per day) and asked which to use; S10 correctly declined the
  baseline the question never gives.

## Issues found (by owner)

### Plan / prompts (stats lead + eng lead)
1. **P5 spurious interference persists** — S4, S6, S7, S11, S14, S16 have
   `interference=none` (intake rated spillover none/low) but Plan still adds
   spillover, and the card's headline sentence is about a "30% leak". It
   costs S6 and S14 their designs (switchback) and crowds out the real risk
   (S14 day-of-week, S16 wrong metric). Highest-payoff fix, already in the
   backlog.
2. **Spurious peeking/SRM** quoted on S2, S9, S13 where intake rated them
   none/low.

### Recommend / reviewer (eng lead + stats lead)
3. **Monte Carlo noise presented as a real error.** S13: "reads about 9%
   high even when nothing goes wrong" — the no-failure bias is +8.6% with a
   Monte Carlo SE of ~5% (1.7 SE, inside the noise-aware limit). S15: "about
   20%" for geo — 1.2 SE, also noise.
4. **Sign flipped in the card.** S15 says splitting regions once
   "**under**estimates the lift by about 20%"; the grid's geo bias is
   **+20.1%** (identical in both runs, same seed). Neither the reviewer nor
   validation caught it. Candidate fix: pass the noise-aware verdict per
   cell (works / noisy / breaks) instead of raw bias, and/or a numeric check
   that quoted "high/low" matches the sign.
5. **Main risk not named** even when intake rated it: S5 (spillover HIGH,
   card only describes the protection), S16 (no pushback on revenue as the
   metric), S8 (no underpowered/day-of-week), S17 (unit mismatch).

### Sweeps / summary (stats lead)
6. **Block length rule vs card (S17).** Block sweep: 1d −25.5%, 2d −29.4%,
   3d −15.1%, 7d −2.0%. `sweep_block_days` picks 3 days ("shortest unbiased"
   only because the noise band is wide), while the card correctly says 7.
   The app feeds `best_block_days=3` to the design small print and the
   pre-registration, so the page can show "switching every 7 days" next to
   "(switchback, 3-day turns)" and pre-reg "Turn length: 3 days".
7. **Noisy "Breaks past X" in the crash test** — see HANDOFF (switchback/geo
   under spillover).

### Intake (eng lead)
8. **Per-period follow-up repeats.** S1 ("50,000 weekly customers"): intake
   asked "how many unique customers over the whole test?" in three turns.
   The scripted user can't answer it (harness gap), but a real user who
   doesn't know would see the same question repeatedly. Suggest asking once,
   then proceeding with the stated count and its note.
9. **S17 headcount:** orders aren't people, so `n_users` was declined and
   the simulation ran on the 50,000 placeholder (the confirm card note says
   so), and interference ended `unknown`.

### Benchmark answer key (stats lead, unchanged)
10. S12 (shared dispatch pool → switchback defensible) and S15/S17 (geo with
    10–25 clusters is low-power in the sim) remain the sim-vs-key calls.

## Per-scenario log (arm c)

| ID | Design (right?) | Risk flagged | Notes |
| --- | --- | --- | --- |
| S1 | switchback ✓ | ✓ | per-period follow-up asked 3× (n_users basis week) |
| S2 | user_level ✓ | spurious | reviewer passed; spurious srm/peeking |
| S3 | switchback ✓ | ✓ | trap handled ("only about 70% of the real effect") |
| S4 | user_level ✓ (was ✗) | ✓ | 11.5% power stated; spurious "30% leak" in why |
| S5 | geo ✓ | ✗ | spillover HIGH but not named |
| S6 | switchback ✗ | ✓ | P5: invented leak, nothing shared |
| S7 | user_level ✓ | ✓ | spurious leak in why; peeking HIGH handled |
| S8 | switchback ✓ | ✗ (was ✓) | n_users 300/day kept; power 99.5% so no underpowered risk |
| S9 | cuped ✓ (was ✗) | spurious | pre_days still 28 (user said 3 months) |
| S10 | switchback ✓ | ✓ | 3-day blocks; declined baseline handled |
| S11 | user_level ✓ | ✓ | SRM fix present; spurious leak in why |
| S12 | switchback ✗ | ✗ (was ✓) | defensible (dispatch pool); reviewer fixed a number |
| S13 | user_level ✓ (was ✗) | spurious | noise as "9% high"; 235 s |
| S14 | switchback ✗ | ✗ | P5 invented leak; no day-of-week |
| S15 | switchback ✗ | ✓ | sign flipped ("under-" vs +20.1%); noise |
| S16 | user_level ✓ | ✗ | no wrong-metric pushback; invented leak |
| S17 | switchback ✗ | ✗ (was ✓) | n_users placeholder; card 7 days vs best_block_days 3 |
