# Live end-to-end smoke test — 2026-12-18

Integrated build (`eng-lead-integration` @ `3fe2394`), real Nexus Auto calls,
S1 and S5 only, red team on S1 only. Run from the main checkout root (so
`./.env` is read) with `PYTHONPATH` pointing at the worktree's `src/`, using
`scripts/live_smoke_harness.py`. The harness mirrors the app's results-page
flow: scripted intake chat → `plan.plan` → `run_simulation` + `sweep_cells` +
`sweep_block_days` (200 runs/cell, seed 42) → `recommend.recommend` →
`review_recommendation` → `crash_test_summary` + `guardrails` →
`preregistration_markdown` + `plain_report_markdown` (EN and ES) →
`run_red_team` (S1 only).

Served models this run: `deepseek-v4p1-flash-1214` and `glm-5p3` (Nexus Auto
picked per call; see the routing logs below).

## Summary

| | S1 delivery fee | S5 B2B SaaS upgrades |
| --- | --- | --- |
| Intake | 2 turns, complete, no conflicts | 3 turns, complete, one `target_level` conflict resolved |
| Plan | model: user_level, switchback, geo, cuped; failures none, spillover, srm, peeking, carryover | **fallback** (model reply hit the 4096-token cap); geo only, failures none, spillover, peeking, carryover |
| Design picked | **switchback** (answer key: switchback ✓) | **geo** (answer key: geo ✓) |
| Second-opinion review | **unavailable** — `ValueError: no JSON object found in model output` (Review call used all 4096 completion tokens) | **revise / revised** — revised card adopted (still geo) |
| Red team | 5 attacks invented · 5 passed our validity check · 4 broke the recommended design; fix suggestions shown | not run (by design) |
| Exceptions | none | none |
| Harness wall clock | 411.9 s (logged steps 362.86 s, 63,784 tokens) | 87.7 s (logged steps 87.73 s, 25,884 tokens) |

Both scenarios completed without exceptions. Two real issues surfaced (the
Review call and the S5 Plan call both hit a 4096-token cap on the reasoning
model; see "Bugs and regressions").

## S1 — delivery fee in a shared-driver marketplace

**Intake.** Turn 1: the S1 question from `docs/benchmark-scenarios.md`; the
agent asked about shared resources and assignment level. Turn 2:
"Couriers are shared within a city. And we could turn it on per customer if we
wanted." Reply said everything was covered and asked to confirm. Confirmed
values: food delivery · lowering the delivery fee · orders per customer
(orders per customer per week) · count · baseline 0.8/week · 3% · interference
`shared_supply` ("couriers are shared within a city") · target_level `user` ·
50,000 users / 20 cities / 2,500 per city · 28 days. Risk ratings: spillover
high, carryover medium, peeking low, srm low.

**Plan (model).** Designs `user_level, switchback, geo, cuped`; failures
`none, spillover, srm, peeking, carryover`; sweeps `spillover, peeking,
carryover`; preferred `user_level`. Notes included geo's 20-cluster power
caveat, CUPED not fixing spillover, and the automatic block sweep.

**Simulation.** 20 grid cells, 52 sweep rows, block sweep over 1/2/3/7 days:
bias −34.59 / −20.77 / −18.13 / −7.51%, recommended block length **7 days**.

**Recommendation (model).** Design **switchback** — matches the answer key.

- Title: "Take turns by city, switching every 7 days"
- Why: "Couriers are shared within a city, so splitting customers 50/50 would
  show only **about 73% of the real effect**, while taking turns by city in
  7-day blocks gets within about 8%."
- Do: fix the end date (day 28) in advance and don't stop early; switch all
  cities together every 7 days, with a washout between blocks; check that every
  city logs orders in every block before reading results.
- Check: "each city gets both the lower and regular fee in alternating weeks"
- Remaining risks: `srm, peeking, carryover`

**Second-opinion review.** `verdict=unavailable`, `source=unavailable`,
`reason="ValueError: no JSON object found in model output"`. The Review call
was served by `deepseek-v4p1-flash-1214` and returned
`completion_tokens=4096` (exactly the cap) in 14.69 s: it spent the whole
budget and emitted no JSON. The page would show
`🔎 Second-opinion check unavailable.` and keep the original card (verified in
unit tests; here the original card was kept).

**Crash test (break-even verdicts).**

| Design | If everything goes to plan | People influence each other | Effect lingers after switching |
| --- | --- | --- | --- |
| Split people (`user_level`) | ✅ Works — catches a real effect 94/100 | ⚠️ Breaks past 10% — "10% leaking or more makes it misleading" | ➖ Doesn't apply |
| Take turns by city (`switchback`) | ✅ Works — 100/100 | ✅ Never breaks (up to 50%) | ✅ Works with 7-day turns |
| Split whole cities (`geo`) | ⚠️ Too small to detect | ✅ Never breaks | ➖ Doesn't apply |
| Split people + past behavior (`cuped`) | ✅ Works — 100/100 | ⚠️ Breaks past 10% | ➖ Doesn't apply |

Carryover correctly reads "Doesn't apply" on all non-switchback designs.
Guardrails: peeking ("about 1 in 6" at 7 looks) and SRM ("unlikely here… still
check the split", following the low risk rating).

**Red team.** Headline: **5 attacks invented · 5 passed our validity check ·
4 broke the recommended design**.

| Attack | Result on switchback | Fix or note shown |
| --- | --- | --- |
| Delivery backlog crossing block boundaries | Broke (bias ~70% low, false wins ~10%, coverage ~48%) | Use Split people — it held against this attack |
| Multi-day regional outage | Held up | — |
| Block schedule aligned to weekly cycle | Broke (false wins ~16%, coverage ~88%) | No simulated design held — treat as a remaining risk |
| One-time deal hunters flooding in | Broke (bias ~13% low, coverage ~88%) | No simulated design held — treat as a remaining risk |
| Competitor matches the discount | Broke (bias ~33% low, coverage ~61%) | Use Split people — it held against this attack |

The fix suggestions from the new branch appear in `redteam_table_html`.
Attack `delivery_backlog_spill` needed two retries (one write call hit 8192
completion tokens; the retry succeeded).

**Reports and pre-registration.** `plain_report_markdown` EN (crash test,
guardrails, recommendation) and ES both render; ES translates "Doesn't apply"
as "No se aplica". `preregistration_markdown` renders with the chosen design
and block length. One wording leak: pre-registration says
`What is shared: shared_supply` (raw code) while the report says "people share
couriers, inventory or capacity".

**Routing log (S1).**

| Log | Step | Model | Seconds | Tokens |
| --- | --- | --- | ---: | ---: |
| intake | Parse | deepseek-v4p1-flash-1214 | 5.54 | 3,491 |
| intake | Parse | deepseek-v4p1-flash-1214 | 3.51 | 3,193 |
| plan | Plan | deepseek-v4p1-flash-1214 | 13.84 | 4,497 |
| simulate | Simulate | local Python | 41.09 | — |
| simulate | Sweep | local Python | 163.97 | — |
| simulate | Block sweep | local Python | 7.24 | — |
| recommend | Recommend | deepseek-v4p1-flash-1214 | 9.98 | 8,304 |
| recommend | Review | deepseek-v4p1-flash-1214 | 14.69 | 9,606 (4,096 completion — hit cap) |
| redteam | Red team: propose | glm-5p3 | 9.30 | 2,687 |
| redteam | write ×5 + retries ×4 | glm-5p3 / deepseek-v4p1-flash-1214 | 93.72 | 32,006 |
| **Total** | **17 steps** | | **362.86** | **63,784** |

## S5 — B2B SaaS upgrades by company account

**Intake.** Turn 1: S5 question. Agent asked what the finest assignable level
was; turn 2 answered company accounts, 1,200 companies, ~12 users each. The
agent flagged a conflict (it had recorded `user`, now `account`); turn 3
confirmed. Confirmed values: B2B SaaS · new onboarding flow · active days per
user (per week) · count · baseline 3/week · 4% · interference `shared_account`
· target_level `account` · 15,000 users / 1,200 companies / 12 per company ·
28 days.

**Plan — fallback.** The Plan call returned `completion_tokens=4096` (the cap)
and no JSON; `plan.plan` fell back with
`ValueError: no JSON object found in model output`. The deterministic fallback
still picked the right design: **geo only**, failures `none, spillover,
peeking, carryover`, sweeps `spillover, peeking, carryover`, no rationale or
notes (so "Why these simulations" is empty on the page).

**Simulation.** geo × 4 failures, 200 runs, 20.76 s total; no NaN cells (the
empty-cluster geo fix works on 1,200 clusters / 15,000 users).

**Recommendation (model).** Design **geo** — matches the answer key.
Title "Split whole companies 50/50 for 28 days"; remaining risks `peeking`.

**Second-opinion review — revise/revised (adopted).** Served by `glm-5p3`
(4.25 s, 757 completion tokens):

- Verdict `revise`, source `revised`, card adopted (still `geo`).
- Issues: "Body runs well past the ~80-word limit; the 'why' sentence alone is
  ~60 words." and "R12: assumed values (30% leak, 50% carryover, 7 looks) and
  whether the answer holds across low/mid/high sweep ranges are not stated."
- Revised card: title unchanged; shorter `why` (keeps **about 4% high** at a
  30% leak, **65 times in 100**, peeking **8%** / **1 time in 10**); `do` cut to
  three short bullets; `check` now reads "company split is close to 50/50
  before reading results; assumes 30% leak, 50% carryover, 7 looks — holds
  across all sweep ranges"; remaining risks `peeking`. It passed the same
  `parse_recommendation` validation and jargon check as Recommend.

**Crash test.** `geo`: none → ✅ Works (catches a real effect 65/100);
spillover → ✅ Never breaks (up to 50%); carryover → ➖ Doesn't apply.
Guardrails: peeking ("about 1 in 11" at 7 looks) and SRM ("unlikely here…").

**Reports.** EN and ES reports render; ES crash section uses Spanish templates
and "No se aplica" for carryover.

**Routing log (S5).**

| Log | Step | Model | Seconds | Tokens |
| --- | --- | --- | ---: | ---: |
| intake | Parse ×3 | deepseek-v4p1-flash-1214 | 26.25 | 11,138 |
| plan | Plan | deepseek-v4p1-flash-1214 | 24.21 | 5,375 (4,096 completion — hit cap) |
| simulate | Simulate + Sweep | local Python | 20.76 | — |
| recommend | Recommend | deepseek-v4p1-flash-1214 | 12.24 | 6,301 |
| recommend | Review | glm-5p3 | 4.25 | 3,070 |
| **Total** | **8 steps** | | **87.73** | **25,884** |

## Bugs and regressions found

1. **Review call truncated at 4096 tokens on a reasoning model (medium).**
   On S1 the `Review` call returned `completion_tokens=4096` with no JSON, so
   the review was `unavailable` and the card was not checked. `Recommend` fit
   in 2,093 completion tokens on the same model; the review prompt is larger
   (5,510 prompt tokens) and the model spent the entire cap on hidden
   reasoning. `intake_turn` already retries once with double the budget when
   `finish_reason == "length"`; `review_recommendation` does not. Suggested
   fix: raise the Review cap (e.g. 8192) and/or retry on `finish_reason ==
   "length"` with a doubled cap, like intake does. The failure is handled
   safely (original card kept, "unavailable" note), so it does not break the
   page.
2. **Plan call truncated at 4096 tokens (medium, pre-existing).** On S5 the
   Plan model (`deepseek-v4p1-flash-1214`) used all 4,096 completion tokens
   and returned no JSON, so Plan fell back to deterministic rules. The
   fallback picked the right design (geo) but the page loses the rationale and
   notes ("Why these simulations" is empty). Same class as bug 1 and the Dec
   17 deployed-check issue 2; `PLAN_MAX_TOKENS = 4096` with no retry on
   `finish_reason == "length"`.
3. **Pre-registration shows the raw interference code (low).**
   `preregistration_markdown` writes `What is shared: shared_supply`; the
   plain-language report translates it ("people share couriers, inventory or
   capacity"). Use the same plain labels in the pre-registration.
4. **Empty-arm RuntimeWarnings during red-team scoring (low).**
   The S1 run printed 10 `RuntimeWarning: Mean of empty slice` /
   `invalid value encountered in scalar divide` from `user_level.py:34-35`
   (`relative_lift`, also used by CUPED). Offline checks confirmed the grid and
   all sweep cells are warning-free; the warnings occurred during the red-team
   attack scoring, when an attack leaves one arm with no units. Nothing
   crashed and all five attacks were scored, but `user_level.estimate` /
   `cuped.estimate` should skip an empty arm (return NaN without warnings) the
   way geo now skips empty clusters.
5. **Red-team fix suggestion ignores the design's other known failure (product
   note).** Two courier-marketplace attacks that broke switchback suggested
   "Use Split people — it held against this attack", even though Split people
   breaks under spillover on the same page. The suggestion only checks the
   attack at hand against the other designs. Consider noting the trade-off or
   preferring a design that also survives the crash test.
6. **S1 "why" quotes 73% rather than the answer key's ~70% (observation, not a
   bug).** The recommendation card says splitting customers 50/50 shows "about
   73% of the real effect"; the answer key's ~70% is the 30% leak default,
   while the card appears to quote a nearby sweep point. The design choice and
   direction are right; numbers are model prose from the sweep table.
7. **S5 revised card is noticeably better but still long (observation).** The
   adopted revision cuts the body and adds the R12 assumptions; its `why` is
   still ~55 words. The ~80-word body rule is not enforced by
   `parse_recommendation`, only asked for in the prompt.

## What was verified as working

- Intake loop with scripted user for both scenarios (including a conflict
  round-trip on S5) ends with `complete()` and `ready`.
- Plan → simulation → sweeps → block sweep → Recommend → Review → crash test →
  guardrails → EN/ES reports → pre-registration → red team all run end to end
  with no exceptions.
- Answer-key designs: S1 switchback, S5 geo.
- Second-opinion review: unavailable path (S1, original card kept) and
  revise/adopt path (S5) both exercised live; the Review step is logged in the
  recommend routing log.
- Crash test: carryover "Doesn't apply" on non-switchback designs; block-sweep
  verdict "Works with 7-day turns"; geo empty-cluster fix holds on S5.
- Red team: fix suggestions appear for broke attacks ("Use … — it held against
  this attack" / "No simulated design held — treat as a remaining risk").
- Plain-language reports EN and ES render; Spanish crash section has no
  English prose or internal design IDs.
