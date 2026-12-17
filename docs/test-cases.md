# Manual app test cases

Paste-and-check scenarios for the deployed/local app. Each has the prompt to
paste into the intake chat and what should happen. Numbers assume the app
defaults (200 runs per cell, seed 42, spillover leak 30%, 7 peeking looks,
carryover 0.5) — treat them as approximate (±2 points on rates) since Monte
Carlo noise and intake-extracted specs shift them a little.

These exercise the UI and engine by hand. The stats lead's benchmark
scenarios (15–20, 5 golden) are a separate, hand-labeled set for the agent
benchmark scorer.

Run order tip: restart the server before the first case, and use "New
experiment" between cases.

---

## TC1 — Demo 1: delivery fee (user-level, spillover)

**Tests:** baseline period conversion (week → per day), user-level design
mapping, the spillover story, recommendation pushing back on the preferred
design, SRM guardrails note, grid timing.

**Prompt:**

> We run a food delivery marketplace and want to test dropping our $2.99
> delivery fee to free. Our primary metric is orders per user per week —
> today that's about 0.8 orders per user per week. We'd randomize at the user
> level, 50,000 users across 20 regions, running for 28 days. The smallest
> lift we'd care about is 3%.

**Expected:**

- Intake extracts every field in one turn; confirm card shows "0.8 per week
  means about 3.20 per unit over your 28-day test".
- Designs: user_level (preferred) + switchback. Failures: none, spillover,
  peeking, carryover (no srm, no novelty).
- 8 cells, 1,600 simulated experiments, 200 runs per cell; results in well
  under 30 s (~10–20 s locally).
- user_level: none ≈ 0% bias, FPR ≈ 0.05–0.07, power ≈ 0.95; spillover bias
  ≈ −27%; peeking FPR ≈ 0.14–0.15.
- switchback: none/spillover bias ≈ 0; peeking FPR ≈ 0.18; carryover bias
  ≈ −35%.
- Recommendation names switchback, flags carryover + peeking as remaining
  risks. SRM guardrails note appears under the recommendation.

---

## TC2 — Fitness app free trial (tricky: binary monthly baseline, region unit)

**Tests:** binary metric with geometric period conversion, region →
geo/switchback mapping with geo as the preferred design, placeholder cells,
engine's count-only caveat.

**Prompt:**

> We're a fitness app testing a 7-day free trial for new signups. Our primary
  metric is paid conversion — about 8% of users convert per month today. We
  have 30,000 users in 24 regions, and we plan to run the test for 21 days.
  The smallest lift we'd care about is 1 percentage point. We want to
  randomize by region, since people in the same city influence each other. I
  know region-level tests have less power, but I'd prefer that design anyway.

**Expected:**

- metric_type binary, baseline_period month; confirm/results caption: "8.0%
  per month means about 5.7% over your 21-day test" (geometric conversion —
  a linear one would show 5.6% from 8×21/30, close, so also check the
  caption explicitly names binary conversion).
- experiment_unit region → designs geo (preferred) + switchback; n_regions
  24, n_units 30,000, days 21.
- **Ambiguity check:** "1 percentage point" on an 8% baseline is a 12.5%
  *relative* lift, and `minimum_effect_pct` is relative. Correct: 12.5 (true
  effect 0.125). Wrong: 1 (a 1% relative lift, ~0.08 points). Check which
  number the confirm card shows. Models have produced both.
- Also check n_units: one model run extracted 24 (the region count) instead
  of 30,000.
- Caption notes the engine models count metrics; binary is approximate.
- geo cells are placeholder numbers (no plug-in yet) — instant, not marked in
  the UI yet (known gap). switchback cells are real: none ≈ 0% bias,
  spillover ≈ 0%, peeking FPR ≈ 0.15–0.20, carryover ≈ −30 to −40%.
- Recommendation pushes back on geo (few clusters, low power) or flags it.

---

## TC3 — Demo 2: B2B SaaS upgrades (account-level randomization)

**Tests:** the second demo scenario from the spec — the agent choosing a
different randomization unit; account → geo/switchback mapping.

**Prompt:**

> We're a B2B SaaS product testing a new upgrade offer for the annual plan.
  Our primary metric is upgrade revenue per account per month — roughly $600
  today. We have 800 accounts with about 12 seats each, and teammates on a
  plan influence each other, so randomizing by user feels wrong. We'd run it
  for 6 weeks. The smallest lift we'd care about is 2%.

**Expected:**

- experiment_unit account → designs geo + switchback; account maps to
  cluster_id internally (n_clusters 800 → capped/normalized by intake).
- metric_type amount — caption warns the engine is count-only and results
  are approximate.
- Recommendation discusses account-level randomization and cluster count /
  power; geo cells are placeholders until the geo design lands.

---

## TC4 — Conflict handling (metric switch mid-chat)

**Tests:** contradiction surfacing — a conflicting field is flagged, not
silently overwritten.

**Prompt (two turns):**

> Turn 1: We want to test a new checkout flow. Our metric is orders per user
  per week, about 1.2 per week today.
>
> Turn 2: Actually, our metric is revenue per user per week — about $25 per
  user per week today.

**Expected:**

- Turn 2 shows an unresolved-discrepancy warning naming the field(s)
  (metric, and likely baseline since the unit changed).
- The assistant asks which one to use; the old value is not overwritten
  until the user resolves it.
- After resolving ("use revenue"), the confirm card shows revenue with its
  baseline.

---

## TC5 — Defaults fallback (declined fields)

**Tests:** labeled defaults when the user can't answer.

**Prompt:**

> We're a marketplace thinking about a new ranking algorithm. I'm not sure
  about the exact numbers — orders is the metric, and I don't know the
  baseline or how much traffic we'd have.

**Expected:**

- Assistant keeps asking for missing required fields, then says it will fall
  back to defaults when the user declines.
- Confirm card shows labeled defaults (e.g. baseline 0.8/week, 50,000 users,
  28 days, 3% lift) with the "will default" markers in the extracted line.
- Run completes with the default spec; numbers should match TC1's user_level
  row closely (same defaults, count metric).
