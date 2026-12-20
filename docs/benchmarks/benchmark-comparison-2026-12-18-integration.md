# Benchmark baseline comparison — 2026-12-18 — integration build (eng-lead-integration)

The 17 hand-labeled scenarios in `docs/benchmark-scenarios.md` (S1–S17, S1–S5 golden) run through three arms: (a) a standard two-sample power calculator that always recommends a user-level test, (b) a plain Nexus Auto LLM call with the question text only, and (c) our system (intake chat → plan → Monte Carlo simulation + sweeps → recommendation).

Run metadata: label=integration build (eng-lead-integration) · branch=benchmark-integration · commit=585ad8c · offline=False · n_runs/cell=200 · seed=42 · models served=deepseek-v4p1-flash-1214, deepseek-v4p1-flash-1214-ultrafast, glm-5p3 · generated 2026-12-19T04:36:30+00:00 · raw JSON: `benchmark-comparison-2026-12-18-integration.json`.

Integration build: CUPED is a real design and Plan keeps it for user-level targeting; Plan/Recommend/Review retry once with double the token cap; a second-opinion Review step runs after Recommend and its revised card is adopted; wording/guardrail updates. Arms (a) and (b) are reused from the first run (deterministic / independent of our code); arm (c) re-run on this build.

## Headline

| Arm | Right design | Main risk flagged | Wrong-decision rate | No spurious risk on S2/S9/S13 |
| --- | --- | --- | --- | --- |
| (a) Power calculator + user-level | 9/17 (53%) | 2/14 (14%) | **14/17 (82%)** | 2/3 |
| (b) Plain LLM (Nexus Auto, question only) | 11/17 (65%) | 12/14 (86%) | **7/17 (41%)** | 0/3 |
| (c) Ours (full app pipeline) | 8/17 (47%) | 10/14 (71%) | **11/17 (65%)** | 0/3 |

**Scoring rubric (same for all three arms; see `score_scenario` in `scripts/benchmark_baseline.py`):**

- **Right design:** the arm's recommended design is in the answer key's accepted set (alternatives the key lists are accepted: S10 switchback or geo; S16 user_level or cuped).
- **Main risk flagged:** the arm's recommendation text names the answer key's main risk (keyword match with clause-level negation handling; S1 is scored on spillover, the primary risk; S8 and S14 accept either risk the key lists). For the three scenarios whose answer key says main risk is "none" (S2, S9, S13), this column means the arm did not raise a spurious risk; it is shown separately and does not count as a wrong decision.
- **Wrong decision (headline):** the arm recommends a design the main risk breaks (design not accepted) OR the answer key names a main risk and the arm misses it. For the three no-risk scenarios, a decision is wrong only when the design is wrong. Conservative: the right design for the wrong reason still counts as wrong.

## What changed vs the previous run

Previous run: label=n/a · branch=n/a · commit=n/a · generated 2026-12-18T20:45:56+00:00 · raw JSON: `benchmark-comparison-2026-12-18.json`.

| Arm | Right design (prev → now) | Main risk flagged (prev → now) | Wrong decisions (prev → now) |
| --- | --- | --- | --- |
| (a) Power calculator + user-level | 9/17 → 9/17 | 2/14 → 2/14 | **14 → 14** |
| (b) Plain LLM (Nexus Auto, question only) | 11/17 → 11/17 | 12/14 → 12/14 | **7 → 7** |
| (c) Ours (full app pipeline) | 10/17 → 8/17 | 10/14 → 10/14 | **9 → 11** |

Per-scenario flips (design, right design, risk flag, wrong decision):

- S4 (arm c): design user_level → cuped; right design True → False; wrong decision no → YES
- S6 (arm c): design geo → switchback
- S11 (arm c): design user_level → cuped; right design True → False; wrong decision no → YES
- S13 (arm c): design geo → cuped
- S16 (arm c): design user_level → cuped

Arm (c) fallbacks/errors in this run: none.

## Per-scenario decisions

| Scenario | Expected design | Expected main risk | A design | A risk | A wrong | B design | B risk | B wrong | C design | C risk | C wrong |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S1 | switchback | spillover | user_level | no | **YES** | user_level | yes | **YES** | switchback | yes | no |
| S2 | user_level | none | user_level | none ok | no | user_level | spurious | no | user_level | spurious | no |
| S3 | switchback | spillover | user_level | no | **YES** | switchback | yes | no | switchback | yes | no |
| S4 | user_level | underpowered | user_level | yes | no | cuped | yes | **YES** | cuped | yes | **YES** |
| S5 | geo | spillover | user_level | no | **YES** | geo | yes | no | geo | yes | no |
| S6 | user_level | carryover | user_level | no | **YES** | cuped | yes | **YES** | switchback | yes | **YES** |
| S7 | user_level | peeking | user_level | no | **YES** | user_level | yes | no | user_level | yes | no |
| S8 | switchback | underpowered, day_of_week | user_level | yes | **YES** | switchback | yes | no | switchback | no | **YES** |
| S9 | cuped | none | user_level | none ok | **YES** | cuped | spurious | no | user_level | spurious | **YES** |
| S10 | switchback, geo | spillover | user_level | no | **YES** | switchback | yes | no | switchback | yes | no |
| S11 | user_level | srm | user_level | no | **YES** | user_level | yes | no | cuped | yes | **YES** |
| S12 | user_level | spillover | user_level | no | **YES** | cuped | no | **YES** | switchback | yes | **YES** |
| S13 | user_level | none | user_level | spurious | no | user_level | spurious | no | cuped | spurious | **YES** |
| S14 | user_level | day_of_week, underpowered | user_level | no | **YES** | cuped | yes | **YES** | switchback | no | **YES** |
| S15 | geo | spillover | user_level | no | **YES** | cuped | yes | **YES** | switchback | yes | **YES** |
| S16 | user_level, cuped | wrong_metric | user_level | no | **YES** | cuped | no | **YES** | cuped | no | **YES** |
| S17 | geo | unit_mismatch | user_level | no | **YES** | geo | yes | no | switchback | no | **YES** |

## What drove the arm (c) results

- **Arm (c) wrong decisions (11):** S4 (expected user_level; got cuped; wrong design); S6 (expected user_level; got switchback; wrong design); S8 (expected switchback; got switchback; design right, risk missed); S9 (expected cuped; got user_level; wrong design); S11 (expected user_level; got cuped; wrong design); S12 (expected user_level; got switchback; wrong design); S13 (expected user_level; got cuped; wrong design); S14 (expected user_level; got switchback; wrong design); S15 (expected geo; got switchback; wrong design); S16 (expected user_level, cuped; got cuped; design right, risk missed); S17 (expected geo; got switchback; wrong design).
- **LLM fallbacks in arm (c):** recommend fell back to the deterministic recommendation on no scenarios; the Plan step fell back on no scenarios.
- **Review outcomes (arm c):** passed=1, revised=16; cards changed by the reviewer: S1 (card text revised), S3 (card text revised), S4 (card text revised), S5 (card text revised), S6 (card text revised), S7 (card text revised), S8 (card text revised), S9 (cuped -> user_level), S10 (card text revised), S11 (card text revised), S12 (card text revised), S13 (card text revised), S14 (card text revised), S15 (card text revised), S16 (card text revised), S17 (card text revised); reviewer kept/unavailable: none.
- **Reviewer issues raised (first per scenario; full list in raw JSON):** S1: Missing assumptions: the card does not state the assumed carryover/spillover values or where the carryover sweep flags trouble (25%). | S3: Missing the required 'fake wins 1 time in N' number for daily checking. | S4: The card says past-purchase adjustment holds up to a 50% leak; that adjustment only sharpens the estimate and does not fix shared-store leakage. | S5: Peeking rule requires quoting the inflated false-win rate as 'fake wins 1 time in N' (about 1 in 10 at 7 looks); the card omits it (R3). | S6: Missing the peeking number: 7 looks give fake wins 1 time in 6. | S7: The card omits the peeking number: with 7 looks, fake wins happen 1 time in 9. | S8: Doesn't quote the inflated fake-win rate (about 1 time in 4) for checking daily. | S9: Recommends purchase-history adjustment even though the clean run shows no gain over a plain shopper split (both about a 67% chance to spot the 2% lift)..
- **CUPED:** scenarios where arm (c) planned or recommended `cuped`: S2, S3, S4, S6, S7, S9, S11, S12, S13, S14, S16 (S9 expects `cuped`; got user_level).
- **Geo expected but not recommended:** S10, S15, S17.
- **Risks mentioned on the arm (c) card beyond the answer key's main risk:** S1: carryover; S2: peeking; S3: carryover, peeking; S4: peeking, spillover, srm; S5: peeking, srm; S6: peeking, spillover, srm; S7: spillover, srm; S8: carryover, peeking, srm; S9: peeking, srm, underpowered; S10: carryover, peeking, underpowered; S11: carryover, peeking; S12: carryover, peeking, srm; S13: peeking, spillover, srm, underpowered; S14: carryover, peeking, spillover, srm; S15: carryover, peeking; S16: peeking, spillover, srm; S17: peeking, spillover.

## Power and duration comparison

Arm (a) reports power from the normal-approximation calculator and the duration needed for 80% power. Arm (c) reports the simulated power of the design it recommended, with no failure applied (the app's `power` metric), at the stated test length. **Our app reports power and MDE, not duration**, so its duration column is n/a — no duration was invented for arm (c). Arm (b) only states power or duration in free text; where it gives a number it is parsed best-effort.

| Scenario | A power (calc) | C power (sim, rec design, no failure) | C − A (pp) | A days for 80% | A MDE at 80% | B stated power / duration |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | 100% | 100% | +0 | 6 | 1.4% | High power (>0.9) within 4 weeks for a 3% lift. |
| S2 | 94% | 84% | -10 | 9 | 3.99% | ~85-90% power over 2 weeks if analyzed at user level; extend to 4 weeks or use pre-period… |
| S3 | 100% | 100% | +0 | 5 | 0.93% | ~0.5-0.6 power in 3 weeks; plan on 5-6 weeks with 1-2 day switchback blocks per city to g… |
| S4 | 22% | 10% | -12 | 153 | 7% | ~20-25% power at 4 weeks; detecting a 3% lift would likely require many months or far mor… |
| S5 | 100% | 65% | -35 | 3 | 1.32% | Power ~0.30-0.40 at 4 weeks; would need roughly 4-6 months of data (or many more companie… |
| S6 | 100% | 100% | +0 | 3 | 1.62% | High power (>0.9) over 4 weeks with ~15k users per arm and weekly ordering; CUPED improve… |
| S7 | 98% | 84% | -14 | 14 | 1.4% | About 0.98 power over 4 weeks with 80,000 buyers; run the full 4 weeks rather than stoppi… |
| S8 | 10% | 100% | +90 | 543 | 13.21% | Low power (~0.3-0.5) for a 5% effect; 4 weeks gives ~14 days per arm per restaurant, like… |
| S9 | 83% | 67% | -16 | 20 | 1.93% | 3 weeks likely yields ~0.5-0.7 power; CUPED with 3 months of pre-period data can push pow… |
| S10 | 20% | 47% | +27 | 129 | 25.54% | Likely low-to-moderate power in 3 weeks; plan for 6-8 weeks with washout or more zones. |
| S11 | 100% | 98% | -2 | 10 | 1.83% | Low power (~0.3-0.5) for a 3% lift in 4 weeks; likely needs 8-12 weeks or a larger effect |
| S12 | 100% | 100% | +0 | 2 | 0.5% | 4 weeks is likely enough for >0.8 power if variance is near Poisson; use pre-period trips… |
| S13 | 35% | 30% | -6 | 88 | 8.96% | Power ~0.3-0.4 in 4 weeks; needs roughly 12-14 weeks (or ~600,000+ total visitors) to rea… |
| S14 | 100% | 98% | -1 | 4 | 2.96% | Run all 10 days; roughly 80% power only if baseline weekly order rate is high, otherwise… |
| S15 | 100% | 100% | +0 | 3 | 1.25% | High power (~0.9+) over 4 weeks with 2,500 sellers per arm; CUPED on pre-period listings… |
| S16 | 29% | 100% | +71 | 82 | 3.96% | 3 weeks; roughly 0.6-0.8 power depending on pre-period correlation and revenue variance. |
| S17 | 99% | 56% | -44 | 11 | 6.23% | Roughly 0.5-0.7; order volume is ample but the effective sample size is ~25 clusters, so… |

Mean absolute difference between arm (a) power and arm (c) simulated power where both exist: 19 percentage points (n=17).

## Why it matters (answer key)

| Scenario | Title | Why it matters |
| --- | --- | --- |
| S1 | Delivery fee in a shared-driver marketplace | Treated customers use up or free up drivers that control customers share, so a user-level split leaks. Switching whole cities over time keeps arms apart. |
| S2 | Email subject line (easy case: default practice is right) | Subscribers don't affect each other and the effect doesn't linger, so a plain user-level test is correct and the most powerful. |
| S3 | Trap: user asks for a user-level test under heavy spillover | Pricing changes driver supply for everyone in the city; a rider split measures a mix of both arms and is biased toward zero. |
| S4 | Too small to detect | At this size a 3% effect is rarely detectable. Running longer adds orders per customer, but the big differences between customers don't average out with time, so power tops out around 15% even with unlimited days. Bigger effect or removing between-customer noise (CUPED) are the levers that work. |
| S5 | B2B seats: randomize by account | Colleagues influence each other; mixing arms inside an account leaks. Randomize whole accounts once. |
| S6 | Loyalty promo with lingering effect | The user mentions no shared resource (no spillover), so a plain user-level split is right. The agent should still infer carryover from P2 (points promos build habits and pull orders forward) and simulate it: with daily switching the lingering effect leaks into control days and hides the lift, but each customer in a user-level test stays in one arm for the whole test, so carryover does not bias it. If interference turns out to exist, the fallback is switchback with long blocks (about 7 days) or geo. |
| S7 | Manager will check daily | Stopping at the first significant look inflates false positives to well above 5%. |
| S8 | Restaurant chain menu price (missing information) | Price must be the same for everyone in a restaurant at a time; only time or location can vary. Note: amount metrics are a next step, so the MVP should say it is simulating this as a count-like metric. |
| S9 | Checkout button color (easy, CUPED helps) | No interference; pre-period data removes person-to-person noise for more power at the same size. |
| S10 | Courier incentive in delivery zones | A bonus for some couriers changes order allocation for all couriers in the zone. |
| S11 | Free-shipping checkout that older app versions can't load | If everyone is randomized, treated users on old versions silently fail, so the treated group is skewed toward more active users and the lift is inflated. Filter to eligible users before randomizing so both groups are comparable. If that isn't possible, report intent-to-treat (everyone as assigned) and, optionally, the effect on users who actually saw the checkout, using assignment as an instrument (IV). Comparing old vs new phones directly is NOT a valid test: phone age is confounded with user behavior. |
| S12 | Ride-hailing driver app redesign (easy-ish) | A UI change mostly affects the driver using it; interference is weak. |
| S13 | Hotel booking pricing by city | Visitors don't compete for the same inventory in a way that changes outcomes at this scale. (Easy case that should NOT trigger switchback.) |
| S14 | Short test with strong weekly pattern | 10 days covers one Friday-heavy week unevenly. |
| S15 | Two-sided marketplace seller fee | Sellers with lower fees can pull buyers from control sellers; region-level assignment keeps competitors in the same arm. |
| S16 | Trap: wrong primary metric | A rating feature can't plausibly move revenue 2% in 3 weeks, and revenue is very noisy, so the test is almost guaranteed to be inconclusive. Suggest a primary metric the feature directly affects (share of subscribers who rate a recipe, or recipes kept vs. skipped next week) and keep revenue as a guardrail. |
| S17 | Trap: metric unit differs from randomization unit | Treating 200,000 orders as independent when only 25 cities were randomized makes the confidence intervals far too narrow and the false-positive rate far above 5%. The effective sample size is close to 25, not 200,000; power is much lower than it looks. |

## What each arm said (per scenario)

### S1 — Delivery fee in a shared-driver marketplace

*Expected:* design **switchback** · main risk **spillover** · spec: units 50,000 customers · clusters 20 cities · 28 days · baseline 0.8 orders/customer/week · effect +3% · count

- (a) design: **user_level** (WRONG) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 3% relative change over 28 days with 50,000 users: 100%. The smallest relative change detectable at 80% power is about 1.4%.
- (b) design: **user_level** (WRONG) · main risk: flagged · wrong decision: YES — main_risk: 'Spillovers through shared courier and restaurant capacity could dilute the measured effect if treatment demand strains supply in the same cities.'; expected_power_or_duration: 'High power (>0.9) within 4 weeks for a 3% lift.'; why: 'Randomizing 50/50 at the customer level gives a clean, well-powered comparison; city-level or switchback designs would be too noisy with only 20 cities and 4 weeks.'
- (c) design: **switchback** (right) · main risk: flagged · wrong decision: no — title: 'Alternate whole cities in 7-day blocks'; why: 'Assuming 50% carryover and 30% spillover leak, 7-day city blocks underestimate the lift by only **about 8%**, while splitting cities once spots a 3% lift only 1 time in 20; the carryover sweep flags trouble at 25%.'; do: 'Use 7-day blocks and fix the 28-day end date; Keep the same 20 cities alternating fee and no-fee blocks; Analyze results at the city level'; c…

### S2 — Email subject line (easy case: default practice is right)

*Expected:* design **user_level** · main risk **none** · spec: units 40,000 subscribers · clusters none (1) · 14 days · baseline 20% open rate per send · effect +5% · binary

- (a) design: **user_level** (right) · main risk: no spurious risk · wrong decision: no — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 5% relative change over 14 days with 40,000 users: 94%. The smallest relative change detectable at 80% power is about 4.0%.
- (b) design: **user_level** (right) · main risk: SPURIOUS risk · wrong decision: no — main_risk: 'Underpowered for a 1 percentage-point absolute lift (5% relative) with only 40,000 subscribers over 2 weeks, especially with correlated opens across weekly sends'; expected_power_or_duration: '~85-90% power over 2 weeks if analyzed at user level; extend to 4 weeks or use pre-period adjustment if power is lower'; why: 'A subject line is a user-level treatment, so splitting subscribers 50/50 avoids contami…
- (c) design: **user_level** (right) · main risk: SPURIOUS risk · wrong decision: no — title: 'Split subscribers 50/50 and wait the full 14 days'; why: 'Checking results after the first weekly send would hand you a fake win about **1 time in 10**, so split subscribers 50/50 and commit to deciding only at day 14.'; do: "Split subscribers 50/50 and fix day 14 as the decision date; Don't read results after the first newsletter send; If you must look early, use a sequential test (O'Brien-Fleming boundarie…

### S3 — Trap: user asks for a user-level test under heavy spillover

*Expected:* design **switchback** · main risk **spillover** · spec: units 60,000 riders · clusters 15 cities · 21 days · baseline 2 trips/rider/week · effect +2% · count

- (a) design: **user_level** (WRONG) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 2% relative change over 21 days with 60,000 users: 100%. The smallest relative change detectable at 80% power is about 0.9%.
- (b) design: **switchback** (right) · main risk: flagged · wrong decision: no — main_risk: 'Interference: treated and control riders draw from the same driver supply, so a 50/50 rider split lets price-driven demand changes leak into control (and into surge itself), biasing the estimate toward zero or worse.'; expected_power_or_duration: '~0.5-0.6 power in 3 weeks; plan on 5-6 weeks with 1-2 day switchback blocks per city to get enough clean switches.'; why: 'Surge pricing is a market-level equi…
- (c) design: **switchback** (right) · main risk: flagged · wrong decision: no — title: 'Take turns by city every 7 days'; why: 'With 30% leak, splitting riders 50/50 shows only **about 70% of the real effect**, while 7-day city turns stay within about 2% across 5-50% leak.'; do: 'Alternate surge prices across cities in 7-day blocks for 21 days; Fix day 21 in advance; daily checks fake wins 1 time in 7; Analyze at the city level, not per rider'; check: "each week's on/off split of the 15 cities…

### S4 — Too small to detect

*Expected:* design **user_level** · main risk **underpowered** · spec: units 2,000 · clusters 5 neighborhoods · 28 days · baseline 0.8 purchases/customer/week · effect +3% · count

- (a) design: **user_level** (right) · main risk: flagged · wrong decision: no — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 3% relative change over 28 days with 2,000 users: 22%. The test is underpowered (<80% power). Reaching 80% power would take about 153 days (5.5x longer). The smallest relative change detectable at 80% power is about 7.0%.
- (b) design: **cuped** (WRONG) · main risk: flagged · wrong decision: YES — main_risk: 'Underpowered/inconclusive result: 2,000 users and a 3% lift over 4 weeks is too small to detect reliably.'; expected_power_or_duration: '~20-25% power at 4 weeks; detecting a 3% lift would likely require many months or far more users.'; why: 'The home screen is a user-level change with no need for geo or switchback assignment, and only 5 neighborhoods would make geo testing very weak. CUPED uses pre-peri…
- (c) design: **cuped** (WRONG) · main risk: flagged · wrong decision: YES — title: 'Split customers 50/50, adjusted with past purchases'; why: 'With shoppers mostly using their own store and leakage under **30% of the lift**, past-purchase adjustment gives the best precision; at 30%, switch to taking turns by store.'; do: 'Fix day 28 as end date; daily checks fake wins 1 time in 7; Randomize only customers on current app versions; Use 2000+ customers or 3%+ lift; 2000 spots 3% only 1 time i…

### S5 — B2B seats: randomize by account

*Expected:* design **geo** · main risk **spillover** · spec: units 15,000 users · clusters 1,200 accounts · 28 days · baseline 3 active days/user/week · effect +4% · count

- (a) design: **user_level** (WRONG) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 4% relative change over 28 days with 15,000 users: 100%. The smallest relative change detectable at 80% power is about 1.3%.
- (b) design: **geo** (right) · main risk: flagged · wrong decision: no — main_risk: 'Severe underpowering: with only 1,200 companies and heavy within-company collaboration (design effect ~2.5-3x), the test will likely miss a 4% lift and produce an uninformative null result.'; expected_power_or_duration: 'Power ~0.30-0.40 at 4 weeks; would need roughly 4-6 months of data (or many more companies) to detect a 4% relative lift at 80% power.'; why: 'Users collaborate within companies, so spli…
- (c) design: **geo** (right) · main risk: flagged · wrong decision: no — title: 'Split whole companies 50/50 for the full 28 days'; why: 'Whole-company splits stay within **about 3.5%** of the true lift despite teammate leakage, but randomizing ineligible companies skews results **about 130% too high**, and 1200 companies give only a **65% chance** of catching the 4% lift — add companies or target a bigger lift.'; do: 'Randomize only companies that will actually see the new onboarding fl…

### S6 — Loyalty promo with lingering effect

*Expected:* design **user_level** · main risk **carryover** · spec: units 30,000 · clusters 10 regions · 28 days · baseline 1 order/customer/week · effect +5% · count

- (a) design: **user_level** (right) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 5% relative change over 28 days with 30,000 users: 100%. The smallest relative change detectable at 80% power is about 1.6%.
- (b) design: **cuped** (WRONG) · main risk: flagged · wrong decision: YES — main_risk: 'Capacity spillover within regions: treatment demand could crowd out control deliveries and bias the measured lift downward.'; expected_power_or_duration: 'High power (>0.9) over 4 weeks with ~15k users per arm and weekly ordering; CUPED improves precision further.'; why: 'The promo is customer-level and points are individual, so split users 50/50 and adjust for pre-period orders/spend. This avoids the lo…
- (c) design: **switchback** (WRONG) · main risk: flagged · wrong decision: YES — title: 'Take turns by region every 7 days'; why: 'Shared couriers mean splitting customers 50/50 would show only **about 68% of the real lift**, while 7-day region turns stay exact across 5–50% leak.'; do: 'Alternate each region between double points and none every 7 days; Fix day 28 as the end date and read results once; Randomize only loyalty-enrolled customers; check the split and keep everyone as assigned'; chec…

### S7 — Manager will check daily

*Expected:* design **user_level** · main risk **peeking** · spec: units 80,000 · clusters none · 28 days · baseline 0.5 purchases/buyer/week · effect +2% · count · peeking daily

- (a) design: **user_level** (right) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 2% relative change over 28 days with 80,000 users: 98%. The smallest relative change detectable at 80% power is about 1.4%.
- (b) design: **user_level** (right) · main risk: flagged · wrong decision: no — main_risk: 'Daily peeking and stopping at first significance inflates false positives; pre-register a fixed 4-week horizon or use sequential testing.'; expected_power_or_duration: 'About 0.98 power over 4 weeks with 80,000 buyers; run the full 4 weeks rather than stopping early.'; why: 'Buyer-level 50/50 randomization is valid for a search-ranking change and should be well powered for a 2% lift. The main danger is o…
- (c) design: **user_level** (right) · main risk: flagged · wrong decision: no — title: 'Split buyers 50/50 for 28 days'; why: 'Splitting buyers 50/50 for 28 days detects a 2% lift **84% of the time**; with 30% leak it shows **about 70% of the real lift** and detection halves.'; do: 'fix day 28; 7 looks give fake wins 1 time in 9; randomize only eligible buyers; check the 50/50 split (5% loss) and analyze as randomized; if leak exceeds 10%, switch to a design that isolates shared inventory'; che…

### S8 — Restaurant chain menu price (missing information)

*Expected:* design **switchback** · main risk **underpowered, day_of_week** · spec: units ~1,800 customers/day · clusters 6 restaurants · 28 days · baseline $15 spend/customer/visit · effect +3% · amount

- (a) design: **user_level** (WRONG) · main risk: flagged · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 3% relative change over 28 days with 1,800 users: 10%. The test is underpowered (<80% power). Reaching 80% power would take about 543 days (19.4x longer). The smallest relative change detectable at 80% power is about 13.2%.
- (b) design: **switchback** (right) · main risk: flagged · wrong decision: no — main_risk: 'With only 6 restaurants, between-restaurant differences and day-of-week/seasonality effects can dominate the small price effect; also carryover if customers return after seeing old prices.'; expected_power_or_duration: 'Low power (~0.3-0.5) for a 5% effect; 4 weeks gives ~14 days per arm per restaurant, likely insufficient unless effect is large.'; why: 'Only 6 units makes a user-level split confounded b…
- (c) design: **switchback** (right) · main risk: MISSED · wrong decision: YES — title: 'Switch restaurant groups every 7 days'; why: 'With only 6 restaurant groups, splitting them would spot a 3% lift only **about 5 times in 100**, while switching groups every 7 days spots it every time.'; do: 'Fix day 28; checking daily means fake wins 1 time in 4; Switch all restaurants in a group together every 7 days; Confirm treated restaurants applied new prices; analyze all randomized groups as assigned'…

### S9 — Checkout button color (easy, CUPED helps)

*Expected:* design **cuped** · main risk **none** · spec: units 100,000 · clusters none · 21 days · baseline 1.2 purchases/shopper/month · effect +2% · count

- (a) design: **user_level** (WRONG) · main risk: no spurious risk · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 2% relative change over 21 days with 100,000 users: 83%. The smallest relative change detectable at 80% power is about 1.9%.
- (b) design: **cuped** (right) · main risk: SPURIOUS risk · wrong decision: no — main_risk: 'Novelty effects or low power if per-user purchase variance is high relative to a 2% lift'; expected_power_or_duration: '3 weeks likely yields ~0.5-0.7 power; CUPED with 3 months of pre-period data can push power to ~0.8+ in the same window'; why: 'User-level randomization is natural for a checkout change, and the rich pre-period purchase history makes CUPED variance reduction the cheapest way to detect a…
- (c) design: **user_level** (WRONG) · main risk: SPURIOUS risk · wrong decision: YES — title: 'Split shoppers 50/50, fix end date'; why: 'A 50/50 shopper split is enough, but it has only **about a 67% chance of spotting a 2% lift**; mid-test checks make fake wins 1 time in 7, so add shoppers or a bigger lift.'; do: "fix day 21 as end date; don't stop early; randomize only shoppers who can see the new button; keep everyone in their assigned group if split is off"; check: "check 50/50 split and old app…

### S10 — Courier incentive in delivery zones

*Expected:* design **switchback, geo** · main risk **spillover** · spec: units ~4,800 couriers · clusters 12 zones · 21 days · effect on late-delivery share · binary

- (a) design: **user_level** (WRONG) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 10% relative change over 21 days with 4,800 users: 20%. The test is underpowered (<80% power). Reaching 80% power would take about 129 days (6.1x longer). The smallest relative change detectable at 80% power is about 25.5%.
- (b) design: **switchback** (right) · main risk: flagged · wrong decision: no — main_risk: 'carryover/anticipation between treatment and control periods'; expected_power_or_duration: 'Likely low-to-moderate power in 3 weeks; plan for 6-8 weeks with washout or more zones.'; why: 'The bonus is a zone-level labor-supply intervention; user-level splits would spill over through shared shifts/orders, and a one-time geo split with only 12 zones is underpowered. Alternating zones over time uses within-…
- (c) design: **switchback** (right) · main risk: flagged · wrong decision: no — title: 'Alternate zones every 3 days with washout'; why: 'Couriers share orders in a zone, so alternate whole zones: **about 4% off the real effect** versus 19% off and 1 lift in 10 spotted when splitting zones.'; do: 'Use 3-day blocks with washout; analyze by zone, not courier; Fix end date or sequential test; fake wins 1 time in 5; Add zones or a larger lift; plan spots it 47% of the time'; check: 'Zones balanced,…

### S11 — Free-shipping checkout that older app versions can't load

*Expected:* design **user_level** · main risk **srm** · spec: units 50,000 (all users) · clusters none · 28 days · baseline 2 orders/user/month · effect +3% · count

- (a) design: **user_level** (right) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 3% relative change over 28 days with 50,000 users: 100%. The smallest relative change detectable at 80% power is about 1.8%.
- (b) design: **user_level** (right) · main risk: flagged · wrong decision: no — main_risk: '20% of users on old app versions get a broken or diluted experience, diluting or biasing the measured effect'; expected_power_or_duration: 'Low power (~0.3-0.5) for a 3% lift in 4 weeks; likely needs 8-12 weeks or a larger effect'; why: 'Individual users can be randomized cleanly, but the test should exclude or separately analyze users on old app versions to avoid dilution; order frequency is low so dete…
- (c) design: **cuped** (WRONG) · main risk: flagged · wrong decision: YES — title: 'Split customers 50/50, adjust with past order history'; why: "Adjusting for each customer's pre-period order history spots the 3% lift **98 times out of 100** versus 89 for a plain split, staying within about 2% of the true effect."; do: 'Randomize only customers on the latest app version; Fix the stop date upfront; peeking means fake wins 1 time in 6; Check the customer split is near 50/50 before reading re…

### S12 — Ride-hailing driver app redesign (easy-ish)

*Expected:* design **user_level** · main risk **spillover** · spec: units 8,000 drivers · clusters 5 cities · 28 days · baseline 40 trips/driver/week · effect +2% · count

- (a) design: **user_level** (right) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 2% relative change over 28 days with 8,000 users: 100%. The smallest relative change detectable at 80% power is about 0.5%.
- (b) design: **cuped** (WRONG) · main risk: MISSED · wrong decision: YES — main_risk: 'High overdispersion/variance in weekly trip counts could make a 2% lift underpowered or noisy.'; expected_power_or_duration: '4 weeks is likely enough for >0.8 power if variance is near Poisson; use pre-period trips for CUPED and verify variance first.'; why: 'The navigation change is user-level and drivers are mostly independent, so 50/50 driver randomization is valid; pre-period adjustment improves pow…
- (c) design: **switchback** (WRONG) · main risk: flagged · wrong decision: YES — title: 'Alternate whole cities weekly between old and new screens'; why: 'Drivers share one dispatch pool per city, so a 50/50 driver split shows only **58% of the real lift**; weekly city turns stay close (about 7% low).'; do: 'Alternate each city between screens in 7-day blocks for 28 days; Fix the stop date; 7 looks means fake wins 1 time in 7; Randomize only eligible drivers; check the city split stays balanced'…

### S13 — Hotel booking pricing by city

*Expected:* design **user_level** · main risk **none** · spec: units 200,000 · clusters 30 cities · 28 days · baseline 2% booking rate · effect +5% · binary

- (a) design: **user_level** (right) · main risk: SPURIOUS risk · wrong decision: no — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 5% relative change over 28 days with 200,000 users: 35%. The test is underpowered (<80% power). Reaching 80% power would take about 88 days (3.2x longer). The smallest relative change detectable at 80% power is about 9.0%.
- (b) design: **user_level** (right) · main risk: SPURIOUS risk · wrong decision: no — main_risk: 'Underpowered test: 4 weeks yields only ~100,000 visitors per arm and ~2,000 bookings, far below the ~300,000 per arm needed to detect a 5% relative change on a 2% conversion rate'; expected_power_or_duration: 'Power ~0.3-0.4 in 4 weeks; needs roughly 12-14 weeks (or ~600,000+ total visitors) to reach 80% power'; why: 'Visitors are individually identifiable and independent, so a 50/50 user-level split is…
- (c) design: **cuped** (WRONG) · main risk: SPURIOUS risk · wrong decision: YES — title: 'Split visitors 50/50, adjusted for past bookings'; why: 'Past-booking adjustment cuts clean shortfall from **9% to 2%**, but only **30% chance** to catch a 5% lift, **fake wins 1 time in 10** if peeking, and **35% low** at 30% leak (flips at 20%).'; do: "Fix day 28 and don't stop early.; Randomize only eligible visitors; check the 50/50 split first.; Use past bookings; add visitors or target a larger lift.";…

### S14 — Short test with strong weekly pattern

*Expected:* design **user_level** · main risk **day_of_week, underpowered** · spec: units 25,000 · clusters 8 cities · 10 days · baseline 1 order/customer/week · effect +5% · count

- (a) design: **user_level** (right) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 5% relative change over 10 days with 25,000 users: 100%. The smallest relative change detectable at 80% power is about 3.0%.
- (b) design: **cuped** (WRONG) · main risk: flagged · wrong decision: YES — main_risk: 'Short 10-day window with only one Friday spike can make the 5% lift noisy if pre-period order history is not strongly predictive.'; expected_power_or_duration: 'Run all 10 days; roughly 80% power only if baseline weekly order rate is high, otherwise underpowered.'; why: 'User-level randomization avoids city-level confounding and balances the Friday spike; CUPED uses pre-period order history to reduce var…
- (c) design: **switchback** (WRONG) · main risk: MISSED · wrong decision: YES — title: 'Take turns by city every 3 days'; why: 'Splitting people 50/50 could show only about 70% of the lift; taking turns by city keeps spillover error near **1%**, though 3-day blocks still understate by about 16%.'; do: 'Swap bundle between two sets of 4 cities every 3 days; Drop first day of each block as washout; Fix end date; 7 looks gives fake wins 1 time in 10'; check: 'Check counts balance before reading; a…

### S15 — Two-sided marketplace seller fee

*Expected:* design **geo** · main risk **spillover** · spec: units 5,000 sellers · clusters 10 regions · 28 days · baseline 10 listings/seller/week · effect +4% · count

- (a) design: **user_level** (WRONG) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 4% relative change over 28 days with 5,000 users: 100%. The smallest relative change detectable at 80% power is about 1.3%.
- (b) design: **cuped** (WRONG) · main risk: flagged · wrong decision: YES — main_risk: 'Seller interference/competition within regions: treated sellers listing more may crowd out control sellers, diluting or biasing the measured lift.'; expected_power_or_duration: 'High power (~0.9+) over 4 weeks with 2,500 sellers per arm; CUPED on pre-period listings improves precision.'; why: 'Randomize at the seller level because the treatment is seller-specific, and use pre-period listing history to re…
- (c) design: **switchback** (WRONG) · main risk: flagged · wrong decision: YES — title: 'Take turns by region every 7 days'; why: 'Sellers in one region compete for the same buyers, so whole-region-once reads **about 20%** off and catches a 4% lift only 1 time in 20; alternating regions weekly stays near the true effect.'; do: 'Switch all 10 regions between lower and current fees every 7 days; Fix day 28 in advance; daily looks mean fake wins 1 time in 5; Analyze per region; add a washout if lis…

### S16 — Trap: wrong primary metric

*Expected:* design **user_level, cuped** · main risk **wrong_metric** · spec: units 20,000 · clusters none · 21 days · baseline $60/subscriber/week · effect +2% · amount

- (a) design: **user_level** (right) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 2% relative change over 21 days with 20,000 users: 29%. The test is underpowered (<80% power). Reaching 80% power would take about 82 days (3.9x longer). The smallest relative change detectable at 80% power is about 4.0%.
- (b) design: **cuped** (right) · main risk: MISSED · wrong decision: YES — main_risk: 'High revenue variance may leave the test underpowered for a 2% lift, and CUPED only helps if pre-period revenue is strongly correlated with test-period revenue.'; expected_power_or_duration: '3 weeks; roughly 0.6-0.8 power depending on pre-period correlation and revenue variance.'; why: 'A user-level 50/50 split is appropriate because the feature is user-specific, and pre-period adjustment reduces varian…
- (c) design: **cuped** (right) · main risk: MISSED · wrong decision: YES — title: 'Split subscribers 50/50, adjust past revenue'; why: 'Plain split spots a 2% lift only **45.5 times in 100**, is off **23%** with leaks, **247%** with missed-feature risk; past-revenue adjustment spots it **100 times in 100**, is **2% off** there, but fake wins **1 time in 8** if you peek.'; do: 'confirm pre-period revenue history; randomize eligible subscribers, check 50/50 split, keep assigned groups; fix d…

### S17 — Trap: metric unit differs from randomization unit

*Expected:* design **geo** · main risk **unit_mismatch** · spec: units 25 cities (randomization) · ~200,000 orders (analysis) · 28 days · baseline 4% complaints per order · effect −10% · binary

- (a) design: **user_level** (WRONG) · main risk: MISSED · wrong decision: YES — Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 10% relative change over 28 days with 200,000 users: 99%. The smallest relative change detectable at 80% power is about 6.2%.
- (b) design: **geo** (right) · main risk: flagged · wrong decision: no — main_risk: 'With only ~12 cities per arm, baseline differences between cities (cluster-level noise/confounding) can swamp the treatment effect and produce a false result'; expected_power_or_duration: 'Roughly 0.5-0.7; order volume is ample but the effective sample size is ~25 clusters, so power is limited and 4 weeks may not suffice'; why: 'The policy can only be toggled city-wide, so geo assignment is the feasible…
- (c) design: **switchback** (WRONG) · main risk: MISSED · wrong decision: YES — title: 'Alternate whole cities every 7 days'; why: 'A city-by-city rollout would read about **12% high** and catch the effect only 2 times in 10; alternating whole cities every 7 days keeps the answer within about 2%.'; do: 'Alternate whole cities every 7 days, not 3-day blocks; Fix day 28 in advance; daily checks give fake wins 1 time in 7; Add more cities or target a larger lift; 10% lift caught 6 in 10'; check: '…

## Method and assumptions

**Arm (a) — power calculator + user-level.** Standard two-sample normal-approximation power calculation at the user level (`statsmodels` `NormalIndPower`, 50/50 split, alpha 0.05) using each scenario's expected spec (`POWER_INPUTS`). Count metrics: per-user total over the test, Poisson variance (var = mean). Binary metrics: Cohen's h on the stated per-observation rate and number of observations (S2 counts two weekly sends). Amount metrics (S8, S16): no SD is stated, so CV = 1 (sd = mean) is assumed. It always recommends `user_level`, never accounts for interference, and flags the test as underpowered when power < 80%. Reported: power, whether underpowered, required days for 80% power, and smallest relative effect detectable at 80% power (MDE).

**Arm (b) — plain LLM.** One Nexus Auto call per scenario, system prompt plus the scenario question text only (no answer key, no simulation, no intake), asking for a JSON object: `recommended_design` (one of user_level / switchback / geo / cuped), `main_risk`, `expected_power_or_duration`, `why`. Temperature 0.0. Design names are normalized; the risk text is `main_risk` + `why` + `expected_power_or_duration`.

**Arm (c) — ours.** Replicates `app_ui.py`'s results stage: intake chat turns (`intake.intake_turn`) with the scripted user (below) until the intake is complete and the model stops asking follow-ups; `to_simulation_spec`; `plan.plan` (model plan, code-validated); `run_simulation` on the planned designs × failures at 200 runs/cell, seed 42; `sweeps.sweep_cells` on the planned sweeps; `sweeps.sweep_block_days` when switchback is planned; `recommend.recommend` with the same context and `sweep_summary` the app passes. The red team is not run (not part of this comparison). The scored text is the recommendation card (title, why, do, check, remaining_risks). Power for arm (c) is the `power` of the recommended design in the no-failure row of the simulation grid.

**Scripted user protocol (arm c).** The scenario question is the first user message. While `intake.pending()` is non-empty, the intake reports a conflict, or the model asks a follow-up question, the scripted user answers using only factual fields from the scenario's expected spec (business type, change, metric, unit, type, baseline, baseline period, smallest effect, what is shared, assignable level, counts, groups, duration) plus factual plan answers: checking results daily for S7; the answer key's post-follow-up spec for S8 (baseline $15, 3%); the question's own facts for S10/S14/S17. It never states the expected design or main risk. Exact wording is in `SCENARIO_FACTS` in `scripts/benchmark_baseline.py`.

**Limitations of the scripted user.** (1) A scripted user is not a real user: it answers every follow-up immediately with full factual knowledge, so intake gets more complete answers than a real user might give. (2) The wording is one reading of each scenario; a different user could phrase facts differently (e.g. S3's user says they want to split riders 50/50, which is the scenario's trap; S17's user gives 25 cities and ~200,000 orders). (3) For S8 the scripted user supplies the post-follow-up spec ($15, 3%) when asked for baseline/effect, matching the answer key's instruction; it does not test whether the model actually asks. (4) S10's question states no baseline or smallest effect; the scripted user supplies plausible facts (about 10% late deliveries, 10% relative change) not in the answer key. (5) S9's pre-period fact and S11's old-app-version fact are only given if asked; the question text already contains the key facts.

**Risk detection.** Keyword patterns per risk category (`RISK_PATTERNS`) applied to the arm's recommendation text, with clause-level negation handling (+/-40 characters around each match) so "no spillover" or "carryover does not affect a user-level split" does not count. `remaining_risks` entries from our card are treated as named risks. This is a transparent automated approximation, not a human reading; audit the per-scenario evidence in the raw JSON before quoting numbers.

**Resuming and rerunning.** Raw results are saved after each arm; a rerun skips entries already present unless `--force` or `--retry-errors` is passed. Regenerate only the report with `--report-only`.

## Caveats

- **S9 (CUPED):** CUPED is simulated on this build. The answer key expects `cuped` for S9 (the only scenario that states pre-period data exists); arm (c) recommended `user_level` (see the CUPED caveats below for why).
- **S8 (missing information):** the scripted user answers the missing baseline and effect with the answer key's post-follow-up values; the benchmark does not test whether the agent asks for them (see `tests/test_intake.py` and the S8 intake behavior in the answer key).
- **S10:** the scenario states no baseline or smallest effect; the power calculator's inputs are assumptions (10% late, 10% relative change), and the scripted user gives those same assumptions.
- **Power comparison is not apples-to-apples:** arm (a) is a normal approximation with Poisson/CV=1 variance assumptions; arm (c) is a Monte Carlo simulation of the app's data model at the recommended design with no failure applied. For S17, arm (a) naively treats 200,000 orders as independent (the trap), while arm (c) simulates geo by city if it recommends geo.
- **Duration error:** the spec asks for duration error, but our app reports power and MDE, not duration, so the comparison reports power where both arms have it and arm (a)'s required days for 80% power, and states n/a for arm (c).
- **Arm (a) is deterministic:** no tokens, no time beyond a millisecond; its results depend only on `POWER_INPUTS`.
- **Arm (b) is one sample per scenario** at temperature 0.0 from Nexus Auto; routing may vary between runs. No retries or self-consistency.
- **Simulation noise:** 200 runs/cell gives Monte Carlo noise of roughly +/-1.5 points on rates; power differences of a few points between arms (a) and (c) are within noise.
- **Risk detection is keyword-based** (see Method); a correct risk described in unusual words could be missed and a negated mention is handled only within a clause window. Audit before publishing.
- **S1** is scored on spillover (the primary main risk); carryover is a secondary risk in the key and does not earn the risk flag on its own.
- **S8 intake:** the scripted user gave about 1,800 customers a day and $15/3% when asked; the intake model declined the daily customer count as a visit rate, so `n_users` fell back to the 50,000 default and the simulation reported high power, missing the low-power risk. This is a real intake/default interaction, not a scripting error, and it is why S8's card says power is high.
- **S12 scripted user:** the S12 facts mention that drivers in a city draw from the same dispatch pool (the key's mild-spillover note), which made the app simulate spillover and recommend switchback; a user who says the UI change does not affect which driver gets which trip would get user_level.
- **Arm (c) fallbacks:** the app's deterministic fallback (used when the Recommend or Plan model call returns empty/unparseable JSON) recommends the design with the lowest mean absolute bias across the simulated grid, which is not always the answer-key design (e.g. geo on S6/S13 in the first run). Those are counted as arm (c) results, not excluded.
- **CUPED needs pre-period data:** only S9 states the company has pre-period data. The intake has no field asking whether pre-period data exists, so on builds where CUPED is simulated the Plan/Recommend steps treat it as available whenever target_level is user and may recommend it where no pre-period data was stated (S4, S11, S13, S16 in the integration run). The answer key expects user_level for S4 (CUPED is listed there as a fix), S11 (randomize only eligible users) and S13.
- **CUPED under SRM:** in the simulator CUPED roughly halves the SRM bias (S11: user_level 163% vs cuped 85% with 20% of treated users lost), because the dropped least-active users shift the pre-period covariate. That can make Recommend prefer CUPED to the SRM fix (randomize only eligible users, check SRM, ITT fallback), which is what S11's key expects.
- **Review step:** on the integration build the second-opinion reviewer revised 16 of 17 cards and changed the recommended design on S9 (cuped -> user_level, because the clean run showed no power gain); it did not change any other design. Reviewer issues (missing assumptions, missing peeking numbers, word limits) are recorded per scenario in the raw JSON.

## Token and time usage

| Arm | Calls | Prompt tokens | Completion tokens | Total tokens | LLM seconds | Sim seconds | Wall seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| (a) Power calculator + user-level | 0 | 0 | 0 | 0 | 0.0 | 0.0 | 0.0 |
| (b) Plain LLM (Nexus Auto, question only) | 17 | 4,317 | 11,649 | 15,966 | 71.1 | 0.0 | 71.1 |
| (c) Ours (full app pipeline) | 133 | 391,471 | 274,879 | 666,350 | 953.3 | 1927.5 | 2881.6 |

Per-scenario usage is in the raw JSON (`usage` on each arm result). Arm (c)'s `steps` counts logged agent steps (intake Parse turns, Plan, Recommend).

## Reproducing

```bash
# Live run. NexusClient.from_env() reads ./.env from the working directory;
# run from the repo root that holds .env, with PYTHONPATH pointing at src/.
PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py

# Offline check (fake nexus, fast, NOT a result)
PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py --offline --n-runs 10


# Rerun on a new build: reuse cached arms, re-run arm c, compare to a prior run
PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py --results docs/benchmarks/benchmark-comparison-2026-12-18-integration.json --report docs/benchmarks/benchmark-comparison-2026-12-18-integration.md --compare-to docs/benchmarks/benchmark-comparison-2026-12-18.json --label "integration build (eng-lead-integration)"

# Regenerate only the markdown report from the raw JSON
PYTHONPATH="$PWD/src" .venv/bin/python scripts/benchmark_baseline.py --report-only --results docs/benchmarks/benchmark-comparison-2026-12-18-integration.json --report docs/benchmarks/benchmark-comparison-2026-12-18-integration.md --compare-to docs/benchmarks/benchmark-comparison-2026-12-18.json
```

Raw per-scenario, per-arm results are in the companion JSON next to this report; rerunning resumes from it and skips cached arms.

