# Manual app test cases

Paste-and-check scenarios for the deployed/local app. Each has the prompt to
paste into the intake chat and what should happen. These exercise the UI and
engine by hand; the stats lead's benchmark scenarios (15–20, 5 golden) are a
separate, hand-labeled set for the agent benchmark scorer (`docs/benchmark-scenarios.md`).

**What is deterministic vs model-dependent.** Plain code owns the UI structure
(landing page with hero, crash-test grid illustration, four "How it works"
cards and the **Start crash-testing your experiment** button; chat intake below
the hero; confirm card; 5-step bar; recommendation card; collapsed crash test
with its break-even grid; guardrail cards; Show the math with its charts and
table-details expanders; red team card; downloads),
baseline conversion captions, defaults labels, Plan feasibility rules and
fallback plans, the crash-test verdicts, and the routing-log shape. The model
owns what it extracts from prose (field values, conflicts, risk ratings), which
designs and failures Plan chooses and its rationale, the recommendation wording,
the second-opinion outcome, and the red-team attack ideas. Where an expectation
is model-dependent it says so; check the *shape* and the *direction* first,
then the exact values.

**Numbers are approximate.** App defaults: 200 runs per cell, seed 42, 50/50
split, spillover leak 30%, peeking 7 looks, carryover 0.5. Monte Carlo noise
moves rates by about ±1–2 points at 200 runs and bias by several points, and
model-extracted specs (counts, periods, effects) can shift them further. Treat
the numbers below as rough ranges; the crash-test labels and directions are the
stable part.

**Known gaps to expect.** Intake does not ask how often results will be checked
(the peeking sweep covers 2, 4, 7, 14 and 28 looks; the default is 7); the
`novelty` failure mode is cut and stays a placeholder (not planned, not in the
grid); the engine models count metrics (binary/amount are recorded but
approximate, with a caption); red-team fix suggestions name a surviving
simulated design rather than re-tuning parameters; the "skip the first day"
washout suggestion is not simulated yet; with very many clusters and few users
per cluster (TC3: 1,200 companies, 15,000 users) a Monte Carlo run can draw an
empty cluster, which makes `geo.estimate` divide 0 by 0 and can show a NaN
`bias_pct` in the raw results table (engine edge bug, see TC3).

Run order tip: restart/reboot the app before the first case. The app opens on
the landing page; click **Start crash-testing your experiment** to open the
chat below the hero. Between cases use **New experiment** (it returns to the
landing page; click Start again) — **Edit setup** returns to intake with the
chat intact.

---

## TC1 — Demo 1: delivery fee (S1, shared drivers → switchback, 7-day turns)

**Tests:** facts-only intake, baseline period conversion (week → per day),
confirm card waits for the model's ready turn and shows the conversion caption,
Plan choosing candidates from the fixed library, 200 runs/cell + sweeps +
block-length sweep, crash-test break-even grid and guardrail cards, the
recommendation card + grey "Checked by a second model." line, Show the math
with its charts and "Show table details" expanders, red team card + timing
box, downloads.

**Prompt (S1 from `docs/benchmark-scenarios.md`):**

> We run food delivery in 20 cities with about 50,000 weekly customers. We want
> to test lowering the delivery fee to see if people order more. Customers
> order about 0.8 times a week. We'd be happy with a 3% lift. We have 4 weeks.

Answer any follow-up (typical: shared drivers / what can be assigned — e.g.
"Couriers are shared within a city. We could turn it on per customer if we
wanted."; if asked how often results will be checked, say "Only at the end" or
"We'll check once a week").

**Expected:**

- **Intake / confirm card.** The card appears only after the model's turn is
  `ready` with no question and every required field is collected or declined
  (it should not jump ahead of a clarifying question). It shows: business type
  (food delivery), metric orders, unit orders per user per week, type count,
  baseline 0.8, period week, smallest lift 3%, shared "Shared couriers /
  inventory / capacity", finest level "Each user", 50,000 users, 20 groups,
  2,500 per group, label "city", 28 days. Caption under the baseline:
  **"0.8 per week means about 3.20 per unit over your 28-day test"**.
  Deterministic: the caption and the editable fields. Model-dependent: exact
  field wording and whether it asks follow-ups.
- **Plan (model-dependent).** Usually designs `user_level` (preferred) +
  `switchback`, sometimes also `geo`; failures typically `none`, `spillover`,
  `carryover` (and `peeking` only if it infers mid-test checks); usually no
  `srm`. If the Plan model call fails, the deterministic fallback
  (`intake.plan_designs` + `GRID_FAILURES`) gives `user_level`, `switchback`,
  `geo` × `none`, `spillover`, `peeking`, `carryover` (12 cells).
- **Simulate.** 200 runs per cell; the 5-step bar (Understand, Plan, Simulate,
  Recommend, Red team) highlights the step running now (▶) while Plan /
  Simulate / Recommend / Red team run, the Simulate step shows "N pretend
  experiments", and the spinner reads "Planning the simulations…", then
  "Running simulations…", then "Writing recommendation…", then
  "Second-opinion check…". On Community Cloud the whole run has taken ~2–3
  minutes; locally it is faster.
- **Approximate results at the defaults (200 runs, seed 42; 3 designs × 4
  failures):**
  - `user_level` ("Split people"): none ≈ 0% bias, FPR ≈ 0.05–0.07, power
    ≈ 0.95; spillover bias ≈ −27% (shows about 70% of the real effect);
    peeking FPR ≈ 0.14–0.15; carryover ≈ 0% (does not switch arms).
  - `switchback` ("Take turns by city"): none/spillover bias ≈ 0, power ≈ 1.0;
    peeking FPR ≈ 0.18–0.20; carryover at 1-day blocks ≈ −35% (bias) with
    coverage well below 95%; the block-length sweep over 1/2/3/7 days
    recommends **7-day turns** (bias shrinks toward 0 as turns lengthen).
  - `geo` ("Split whole cities"): none ≈ 0% bias but power ≈ 0.05–0.10 (20
    clusters is too few for a 3% effect) → "Too small to detect"; spillover
    never breaks (whole cities stay in one arm); carryover does not apply.
- **Results page order.** Each section has its own header and a divider:
  **Our recommendation** → **Crash test** → **Show the math** → **Red team: we
  tried to break this recommendation** → **Downloads**. Buttons are
  content-width, not full-width.
- **Crash test (collapsed by default).** Header **Crash test** with the caption
  "How much can go wrong before each design breaks? Open the grid to see every
  design against what could go wrong."; collapsed expander label
  `Show the ✅/⚠️/❌ grid for every design × what could go wrong`. Inside it,
  subheading "How much can go wrong before each design breaks?"; caption about
  200 pretend experiments per step.
  Columns: **If everything goes to plan**, **People influence each other**
  (subtitle from the intake's spillover risk rating, e.g. "couriers are shared
  within a city · likely HIGH for you"), **Effect lingers after switching**.
  - "Split people": green Works (or Too small); red/amber under spillover
    (breaks once a small share leaks, e.g. "Breaks past 10%" with **Fix:** take
    turns by region (switchback) or split whole regions (geo)); grey
    **Doesn't apply** under carryover.
  - "Take turns by city": green Works; green **Never breaks** under spillover
    (holds up at every amount tested up to 50%); carryover judged at the
    recommended block length → green **Works with 7-day turns** (shorter turns
    give a misleading answer).
  - "Split whole cities" (if planned): amber **Too small to detect** with
    **Fix:** raise the smallest effect worth detecting, add more people, or use
    past behavior (CUPED); green Never breaks under spillover; grey Doesn't
    apply under carryover.
  - Legend "How to read each box" (green / amber / red cards).
- **Guardrail cards under the grid** (not columns):
  - ⚠️ **Stopping early when it looks good — affects every design the same
    way**; message quotes the recommended design's false-win odds at the
    default 7 looks over 28 days (e.g. "…from 1 in 20 to about 1 in 6" for
    switchback, 1 in 7 for user_level); fixes: pick the end date now and don't
    stop at the first good-looking result; if you want to stop early, use a
    sequential test (e.g. O'Brien-Fleming).
  - ❌ **Some people never get the change — affects every design the same
    way**; wording follows the intake's SRM risk rating (a low/none rating
    gives a calm "still check the 50/50 split" note; medium/high keeps the
    concrete "about 160% upward bias" example). Fix: chi-square check of the
    split before trusting results.
- **Recommendation card.** Green card at the top: title names the design in
  plain words (e.g. "Take turns by city, switching every 7 days"), small print
  "(switchback, 7-day turns)", a one-sentence why with the key crash-test
  number in **bold**, up to 3 "Do:" bullets, "Check before trusting results:"
  line, and the app-appended catch-rate sentence from the no-failure cell
  (e.g. "It catches a real effect of your size 100 times out of 100."). Under
  it, a grey line: `Checked by a second model.` (with a note when the second
  model revised the card, e.g. `revised (…)`, when the rewrite failed the
  checks and the original card was kept, or when the second model disagrees on
  the design; empty for a deterministic fallback). The recommendation should push back
  on the preferred `user_level` and name switchback (model-dependent wording;
  a deterministic fallback shows the caption "Deterministic fallback — …").
- **Red team card.** Header "Red team: we tried to break this recommendation"
  (after Show the math); content-width button "Run red team"; after running: headline "N attacks
  invented · M passed our validity check · K broke the recommended design",
  table columns What could go wrong / What it did to the recommended design /
  Fix or note (a fix names a surviving simulated design, or "No simulated
  design held — treat as a remaining risk"), and the purple timing box "How the
  AI did this (Fireworks Nexus routing)" with Total vs ~sequential seconds.
  "Technical details" expander holds ranked attacks, raw results per attack ×
  design, rejected attacks, and attack-writing time by served model.
- **Show the math (collapsed, above Red team).** Header **Show the math**;
  collapsed expander `Raw numbers, sweeps, simulation settings, full routing log`:
  - **Why these simulations** (plan rationale + notes).
  - **Settings** metrics (Cells, Simulated experiments, True effect, Runs per
    cell), the baseline caption, and the settings table (Days, People, Groups,
    Split, spillover/peeking/carryover/SRM defaults, Seed 42).
  - **Raw results at the default strengths**: a **Metric** dropdown and a
    grouped bar chart (one group per failure mode, bars per design), with the
    raw results table (Design, Failure mode, Bias %, False-positive rate,
    Power, Coverage, Note) in a collapsed **Show table details** expander.
  - **Failure intensity sweeps** for spillover (5–50%), peeking (2–28 looks)
    and carryover (25–75%): a **Show false-positive rate too** toggle and a
    line chart per failure mode with per-design break-even captions above each
    chart; each sweep's table sits in its own collapsed **Show table details**
    expander.
  - **Switchback block length** (1, 2, 3, 7 days): a chart with a
    **Recommended** marker, the caption "Recommended block length: 7 days."
    and the table in a collapsed **Show table details** expander.
  - **Routing log**: table (Step, Model, Seconds, Prompt tokens, Completion
    tokens, Total tokens, Status) with rows Intake, Plan, Simulate, Sweep,
    Block sweep, Recommend, Review, Red team and the totals caption.
- **Downloads.** Header **Downloads**; content-width button "⬇ Download
  pre-registration — design, end date and analysis plan to share with your
  team" (pre-registration.md), then **Plain-language report** with the language
  radio **Report language / Idioma del informe** (English / Español) and the
  content-width button "⬇ Download plain-language report — share the results
  with your team" (experiment-report.md or informe-del-experimento.md). The Spanish report should contain no English
  prose and no internal design IDs, with group words translated ("ciudades").

---

## TC2 — Fitness app free trial (binary monthly baseline, region target; geo is real)

**Tests:** binary metric with geometric period conversion, `target_level`
location (not the old `experiment_unit` field) → geo/switchback with
user_level and cuped removed by feasibility, geo as a real engine design (no
placeholder cells), count-only engine caveat, relative-lift ambiguity.

**Prompt:**

> We're a fitness app testing a 7-day free trial for new signups. Our primary
> metric is paid conversion — about 8% of users convert per month today. We
> have 30,000 users in 24 regions, and we plan to run the test for 21 days.
> The smallest lift we'd care about is 1 percentage point. We want to randomize
> by region, since people in the same city influence each other. I know
> region-level tests have less power, but I'd prefer that design anyway.

**Expected:**

- **Intake.** `metric_type` binary, baseline 0.08, `baseline_period` month,
  `target_level` location, `interference` shared_location, `n_users` 30,000,
  `n_groups` 24, `group_label` region/city, `duration_days` 21. Confirm caption:
  **"8.0% per month means about 5.7% over your 21-day test"** (geometric
  conversion; a linear 8 × 21/30 would show 5.6%, so check the caption is the
  binary/geometric one).
- **Ambiguity check (model-dependent).** "1 percentage point" on an 8% baseline
  is a **12.5% relative** lift, and `minimum_effect_pct` is a relative percent.
  Correct: 12.5 (true effect 0.125). Wrong: 1 (a 1% relative lift). Check the
  confirm card's "Smallest lift worth detecting (%)"; correct it there if
  wrong. Also check `n_users` is 30,000, not 24 (the region count).
- **Engine caveat.** Under Metric type the confirm card shows: "The simulation
  engine currently models count metrics; binary and amount metrics are
  recorded but results are approximate." Results treat the binary baseline as a
  count rate, so read the numbers as approximate.
- **Plan feasibility (deterministic).** `target_level` location removes
  `user_level` and `cuped` ("Removed user_level: the change can't be assigned
  per user in this setup." / same for cuped) if the model proposed them;
  `switchback` is feasible (24 groups ≤ 50, 21 days, not shared-account or
  social-ties); `geo` is feasible (24 clusters ≥ 4). Preferred design is none
  (user_level is not feasible). Typically designs `geo` + `switchback`;
  fallback also gives `switchback`, `geo`.
- **Results (real engine, no placeholder cells).** Geo now runs the real
  cluster estimator (24 regions, 12 vs 12); nothing is instant/placeholder.
  Approximate (200 runs): `switchback` none bias ≈ 0, power ≈ 0.65–0.75, so
  the crash-test cell is green **Works**; `geo` none bias ≈ 0 but power
  ≈ 0.15–0.25 (24 clusters is still few for a 12.5% lift), so its no-failure
  cell is amber **Too small to detect** with the power fix (raise the effect,
  add people, or CUPED). Spillover **Never breaks** for either design (whole
  regions stay in one arm); carryover: switchback is judged at the block
  sweep's recommended turn length, geo is grey **Doesn't apply**. A
  `user_level` row should be absent.
- **Recommendation (model-dependent).** Should push back on or flag the
  user's region-level preference (few clusters, lower power) and may suggest
  switchback or CUPED as the power lever; check it is grounded in the crash
  test numbers rather than echoing the user's preference.

---

## TC3 — Demo 2: B2B SaaS accounts (S5 → geo by company)

**Tests:** account-level target → geo only; shared-account interference rules
out switchback; many clusters (1,200); count metric; facts-only intake.

**Prompt (S5 from `docs/benchmark-scenarios.md`):**

> We sell project-management software to 1,200 companies with about 15,000
> users in total. We want to test a new onboarding flow to increase weekly
> active usage. Users in the same company collaborate a lot. Users are active
> about 3 days a week. Looking for a 4% lift in 4 weeks.

**Expected:**

- **Intake.** `metric_type` count, baseline 3, `baseline_period` week,
  `minimum_effect_pct` 4, `interference` shared_account, `target_level`
  account, `n_users` 15,000, `n_groups` 1,200, `group_label` company,
  `group_size` ≈ 12–13 (15,000 / 1,200 = 12.5; the count-consistency check
  rejects counts more than 20% apart), `duration_days` 28. Confirm caption:
  **"3 per week means about 12.00 per unit over your 28-day test"**.
- **Plan feasibility (deterministic).** `target_level` account removes
  `user_level` and `cuped`; `switchback` is removed because of
  `shared_account` ("Removed switchback: teammates on one account or friends
  tied to each other cannot take turns by group." — it is also over 50
  groups); `geo` is feasible → designs **["geo"] only**, preferred none.
- **Results (real engine).** One design row, "Split whole companies" (small
  print "cluster test"): 1,200 clusters; approximate (200 runs) none bias
  ≈ 0, power ≈ 0.6–0.7, so the no-failure cell should be green **Works**;
  spillover Never breaks (whole companies in one arm); carryover **Doesn't
  apply**. Known edge bug: with 1,200 companies and 15,000 users, an empty
  company can appear in a simulated run and `geo.estimate` then divides 0/0,
  so the raw results table can show a NaN `bias_pct` for geo (the crash-test
  verdicts mostly survive because they skip non-finite bias, but the row is
  visibly odd). Note it rather than treating it as a UI regression.
- **Recommendation (model-dependent).** Names splitting whole companies and
  analyzing at the company level; mentions cluster count/power; no
  `user_level`/`cuped`/`switchback` rows.
- **Caveat:** if a user states revenue (amount) instead of active days, the
  amount caption warns the engine is count-only and results are approximate.

---

## TC4 — Conflict handling (metric switch mid-chat)

**Tests:** contradiction surfacing — a conflicting field is flagged, not
silently overwritten; the confirm card stays hidden until conflicts resolve.

**Prompt (two turns):**

> Turn 1: We want to test a new checkout flow. Our metric is orders per user
> per week, about 1.2 per week today.
>
> Turn 2: Actually, our metric is revenue per user per week — about $25 per
> user per week today.

**Expected:**

- Turn 2 shows an unresolved-discrepancy warning naming the field(s), e.g.
  "Unresolved discrepancy on **metric**: earlier “orders”, now “revenue”" (the
  model may also raise a conflict for `metric_unit`/`baseline`/`metric_type`
  since the unit changed).
- The assistant asks which one to use; the stored value is **not** overwritten
  until the user resolves it.
- Deterministic: while `intake.conflicts` is non-empty the confirm card does
  **not** appear.
- After resolving ("use revenue"), the confirm card shows revenue, $25 per
  user per week (or the extracted unit), and the matching baseline/caption.
- Variant: inconsistent counts (`n_users`, `n_groups`, `group_size` more than
  20% apart) raise a counts warning; the culprit field is dropped until the
  user confirms.

---

## TC5 — Defaults fallback (declined fields)

**Tests:** labeled defaults when the user can't answer; conservative handling
of a declined interference (unknown, never "none").

**Prompt:**

> We're a marketplace thinking about a new ranking algorithm. I'm not sure
> about the exact numbers — orders is the metric, and I don't know the
> baseline or how much traffic we'd have.

Then decline the missing values (e.g. "I don't know the baseline or user
count; we can run 4 weeks and a 3% lift would matter. Nothing is shared.").

**Expected:**

- The assistant asks for missing required fields, then accepts the declines;
  the extracted line marks them "will default: …".
- Confirm card shows the caption **"Using defaults for: … — edit below."**
  and the default values (baseline 0.8 per week → "0.8 per week means about
  3.20 per unit over your 28-day test", 50,000 users, 28 days, 3% lift, count,
  orders per user per week). A declined `interference` is treated as
  **unknown** (conservative), not `none` — if it stays declined, the group
  fields become required/declined too.
- Run completes with the default spec; for the same designs/failures the
  numbers should match TC1's `user_level` row closely (same defaults, count
  metric). Plan choices may differ because interference is unknown.

---

## TC6 (optional) — CUPED (S9, pre-period data)

**Tests:** CUPED as a real design plug-in ("Split people + use past behavior",
small print "CUPED, fewer people needed"): higher power / smaller per-run
spread than `user_level`, and spillover still biases it like `user_level`.

**Prompt (S9 from `docs/benchmark-scenarios.md`):**

> E-commerce site, 100,000 monthly shoppers. We'll test a new checkout button.
> We have each shopper's purchases from the last 3 months. They buy about 1.2
> times a month. 2% lift in 3 weeks.

**Expected:**

- **Intake.** `metric_type` count, baseline 1.2, period month, effect 2%,
  interference none, `target_level` user, `n_users` 100,000, `duration_days`
  21. Caption: "1.2 per month means about 0.84 per unit over your 21-day
  test".
- **Plan (model-dependent).** Typically `user_level` (preferred) + `cuped`
  (or just `user_level`; the model should pick CUPED when pre-period data is
  mentioned). Failures usually `none` (plus any risk it infers).
- **Results.** `cuped` row should have a **smaller `sd_estimate`** and at
  least as much power as `user_level` in the raw results table; both recover
  the effect under `none`. If `spillover` is included, `cuped` breaks in the
  same direction as `user_level` (CUPED is a power booster, not an
  interference fix); carryover is "Doesn't apply" for both.
- **Recommendation (model-dependent).** May recommend CUPED as the power
  booster when pre-period data exists; should not claim it fixes spillover.
