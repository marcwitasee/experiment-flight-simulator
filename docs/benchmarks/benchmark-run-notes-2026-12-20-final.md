# Benchmark run notes — 2026-12-20 — final build (`main` @ `24b8249`)

Arm (c) rerun on all 17 scenarios on the final repo state (Preflight Lab
rename, docs organized, Sunday wording/scoring fixes). Arms (a) and (b) are
reused from the 2026-12-19 run. Report:
`docs/benchmarks/benchmark-comparison-2026-12-20-final.md`; raw JSON alongside;
console log: `docs/benchmarks/benchmark-run-log-2026-12-20-final.txt`.
Generated 2026-12-20T23:09:11 UTC, ~25 min wall (1,522 s), 133 logged steps,
734k tokens, no errors; 3 Recommend fallbacks (S1, S4, S9 — card-rule
validation failures after retry, see below).

## Headline

| Arm | Right design | Main risk flagged | Wrong decisions | No spurious risk on S2/S9/S13 |
| --- | --- | --- | --- | --- |
| (a) power calculator + user_level | 9/17 (53%) | 2/14 | 14/17 (82%) | 2/3 |
| (b) plain LLM | 11/17 (65%) | 12/14 | 7/17 (41%) | 0/3 |
| (c) ours — final run | **14/17 (82%)** | 8/14 (57%) | **8/17 (47%)** | 0/3 |
| (c) ours — 2026-12-19 run | 12/17 (71%) | 8/14 (57%) | 8/17 (47%) | 0/3 |

- Right design improved 12/17 → 14/17 (82%), now clearly ahead of the plain
  LLM (11/17) and the power calculator (9/17).
- Wrong decisions stayed at 8/17 (47%): S12 was fixed (user_level + spillover
  named) and S17's design was fixed (geo), but S1 lost its risk flag (fallback
  card did not name spillover), so the count did not move.
- Golden set S1–S5: 5/5 right design; risk flags: S2, S3, S4 yes; S1 missed
  (fallback), S5 missed.
- Speed: median 80 s per scenario (37 s S5 → 241 s S13 at 200k users); median
  26 s of LLM time, median 41k tokens. Served models:
  deepseek-v4p1-flash-1214-ultrafast, glm-5p3.

## What changed vs the 2026-12-19 run

- **S12 fixed:** now `user_level` (was switchback) and names spillover
  ("drivers share a city trip pool") → right decision. Note: the card's "why"
  still argues taking turns by city is safer while the chosen design is
  `user_level` — a wording inconsistency to clean up.
- **S17 design fixed:** now `geo` (was switchback) with the too-small-to-detect
  card (21% power, 22% lift detectable); the main risk (unit mismatch:
  randomize by city, analyze by order) is still not named → still wrong.
- **S1 lost its risk flag:** Recommend fell back to the deterministic card
  because the model's card broke the card rule requiring the fake-win odds
  ("1 in 6"); the fallback card does not name spillover → wrong decision on a
  golden scenario.
- **S6, S14 still switchback** (expected user_level): Plan still includes
  spillover/carryover/SRM on scenarios with no shared resource (P5).
- **S4, S9 fell back** on card rules (S4: why must compare switchback's 18%
  power and quote the 1-in-8 fake-win odds; S9: must say ~5 weeks for 80%
  power and name people only). Both fallback cards still got the right design
  and the risk flags right, but the card text is generic.
- S2, S9, S13 still raise spurious peeking/SRM.

## Issues found (by owner)

### Recommend / card rules (eng lead + stats lead)
1. **Fallback card can lose the main risk.** S1's deterministic fallback
   recommends switchback correctly but never names spillover, turning a
   golden pass into a wrong decision. Either the fallback should include the
   key risk/fix from the crash test, or the card-rule retry should be more
   forgiving on one failed check instead of discarding the whole card.
2. **S12 card argues against its own design.** Design `user_level`, but the
   "why" says taking turns by city is safer (100% chance). The card rules
   should reject a why that recommends another design.
3. **S5, S8, S16, S17 main risks not named:** S5 spillover (rated HIGH) not
   named; S8 low power not named (see intake issue below); S16 wrong metric
   not pushed back; S17 unit mismatch not named.
4. **S8 block note:** best block 7 days, washout note present; card says
   "catches the effect every time" — over-confident given the amount metric
   and 300 users/day spec.

### Plan (stats lead + eng lead)
5. **P5 spurious interference persists:** S6, S7, S11, S14 have no shared
   resource but Plan still adds spillover (S6 and S14 lose their designs to
   switchback). S6 also adds SRM/peeking/carryover.
6. **S15:** expected geo, got switchback — with 10 regions the sim's geo power
   is low, so Recommend prefers switchback. Sim-vs-key call (unchanged).

### Intake (eng lead)
7. **S8 per-day count:** "300 customers a day" was kept as `n_users=300`
   (basis day) for 6 restaurants, so the simulation shows 100% power and the
   card does not name the low-power risk. The count should probably be
   multiplied by days for the simulation, or the card should flag the
   per-day basis.

### Benchmark answer key (stats lead, unchanged)
8. S12 (shared dispatch pool) and S15/S17 (geo with 10–25 clusters is
   low-power in the sim) remain the sim-vs-key calls. S17 now gets geo right
   but flags "too small to detect" instead of unit mismatch.

## Per-scenario log (arm c)

| ID | Design (right?) | Risk flagged | Notes |
| --- | --- | --- | --- |
| S1 | switchback ✓ | ✗ | Recommend fallback (card rule: fake-win odds 1 in 6); fallback card misses spillover |
| S2 | user_level ✓ | spurious | reviewer revised; peeking/srm |
| S3 | switchback ✓ | ✓ | trap handled; 7-day turns, washout |
| S4 | user_level ✓ | ✓ | Recommend fallback (card rules); 10% power, 11% MDE named |
| S5 | geo ✓ | ✗ | spillover HIGH not named; 65% power, 4.25% lift named |
| S6 | switchback ✗ | ✓ | P5: spillover added with nothing shared |
| S7 | user_level ✓ | ✓ | peeking named (1 in 9); spurious spillover/srm |
| S8 | switchback ✓ | ✗ | n_users 300/day kept; power 100% so no low-power risk |
| S9 | cuped ✓ | spurious | Recommend fallback (card rules: ~5 weeks, unit); spurious srm/peeking |
| S10 | switchback ✓ | ✓ | too-small card (47% power); zone washout |
| S11 | user_level ✓ | ✓ | SRM fix present; spurious leak in why |
| S12 | user_level ✓ (was ✗) | ✓ (was ✗) | fixed; card why still argues for switchback |
| S13 | user_level ✓ | spurious | 241 s; spurious peeking; 9% MDE named |
| S14 | switchback ✗ | ✗ | P5 spillover; no day-of-week pushback; block note 3 days |
| S15 | switchback ✗ | ✓ | spillover named; geo vs switchback sim-vs-key |
| S16 | user_level ✓ | ✗ | wrong-metric pushback missing; too-small card |
| S17 | geo ✓ (was ✗) | ✗ | design fixed; unit mismatch still not named; too-small card |
