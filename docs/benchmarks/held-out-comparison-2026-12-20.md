# Held-out evaluation — H1–H5 (arms (b) and (c))

*Generated 2026-12-20T22:30:49+00:00 · branch `main` @ `395c3e2` · 200 runs/cell · seed 42 · model: auto*
*Label: held-out first run*
*Build note: main @ 395c3e2, no prompt/rule changes; answer keys transcribed from the locked doc before any run; H3 illustrative member count lowered 2M -> 200k after lock (disclosed)*
*Raw results: `/Users/marcwitasee/Project/experiment_flight_test/docs/benchmarks/held-out-comparison-2026-12-20.json`*

## Protocol

The five cases are real published experiments. Expected answers were labeled and Locked by Mayarak on 2026-12-20 11:18 AM (Mexico City), before any run. Answer keys in this harness are transcribed from that locked doc and were not changed after any result was seen.

Written from published cases, labeled before running, not used for tuning, run once. Reported separately from S1–S17; nothing here feeds back into prompts or rules.

**Expected weak spots, stated up front (from the locked doc):**

- **H3** — the app has no network-cluster design and drops geo for social ties, so it will likely answer user_level; counted as right only if it warns about network effects.
- **H2** — delivery time is an amount metric; the MVP simulates counts only. Graded on design and risk; whether the app flags the metric limitation is noted below.

## Headline metrics

Same rubric and same scoring code as the S1–S17 benchmark (`detect_risks`, `normalize_design_name`, and the risk patterns are imported from `scripts/benchmark_baseline.py`, not reimplemented), with one addition: conditional acceptances (H1/H3/H4) add a PARTIAL grade — a conditionally-accepted design without the required warning counts as a wrong decision in the headline (right design, wrong reason). A spurious risk on the no-risk case (H5) is also PARTIAL in the table but, per the S rubric, does not count as a wrong decision. "Wrong decisions" is therefore directly comparable to the S reports.

| Arm | Right design | Main risk flagged | Wrong decisions | right/partial/wrong |
| --- | --- | --- | --- | --- |
| (b) plain LLM | 5/5 (100%) | 3/4 | 1/5 (20%) | 4/0/1 |
| (c) ours | 5/5 (100%) | 3/4 | 1/5 (20%) | 3/1/1 |

n=5: a single case swings any percentage by 20 points, so compare counts, not percentages, with the S1–S17 numbers.

## Required table (arm (c), the app)

| Case | Source | Expected (locked) | App answer | Right/partial/wrong | Reason |
| --- | --- | --- | --- | --- | --- |
| H1 | Holtz et al., Management Science / arXiv 2004.12489 (Airbnb) | cluster randomization (whole markets or groups of competing listings), i.e. geo with cluster = market | geo | right | design geo in accepted set |
| H2 | DoorDash engineering blog (switchback under network effects) | switchback (region × time windows) | switchback | right | design switchback in accepted set |
| H3 | Saint-Jacques et al., arXiv 1903.08755 (LinkedIn ego-clusters) | network cluster randomization (members plus their connections assigned together, e.g. ego-clusters) | user_level | right | design user_level accepted only with warning (user-level only with an explicit warning that it misses the effect on connections (network spillover)); warning satisfied |
| H4 | Deng, Xu, Kohavi, Walker 2013 (Bing, CUPED) | user_level with CUPED (pre-period adjustment) | cuped | wrong | design cuped in accepted set; main risk underpowered not flagged |
| H5 | Matias et al., Scientific Data (Upworthy Research Archive) | user_level | user_level | **partial** | design user_level in accepted set; no main risk expected; spurious risk raised (not counted as a wrong decision, per the S rubric): day_of_week, peeking |

## Reference table (arm (b) plain LLM)

One Nexus Auto call with the question text only (imported verbatim from the S-harness).

| Case | Answer | Right/partial/wrong | Reason |
| --- | --- | --- | --- |
| H1 | user_level | right | design user_level accepted only with warning (listing-level test is acceptable only with an explicit warning that it overstates the effect); warning satisfied |
| H2 | switchback | right | design switchback in accepted set |
| H3 | user_level | right | design user_level accepted only with warning (user-level only with an explicit warning that it misses the effect on connections (network spillover)); warning satisfied |
| H4 | cuped | wrong | design cuped in accepted set; main risk underpowered not flagged |
| H5 | user_level | right | design user_level in accepted set |

## Per-case detail

### H1: Marketplace fee change where listings compete (Airbnb)

- **Source:** Holtz et al., Management Science / arXiv 2004.12489 (Airbnb)
- **Question:** "We run a short-term rental marketplace with about 100,000 active listings in about 500 local markets *(illustrative)*. We want to test raising the guest fee on some listings to see how bookings change. Listings get about 0.8 bookings per week *(illustrative)*. We'd like to detect a 3% change in bookings over 4 weeks."
- **Expected design (locked):** cluster randomization (whole markets or groups of competing listings), i.e. `geo` with cluster = market
- **Accepted alternatives (locked):** none at the design level; listing-level test is acceptable **only** with an explicit warning that it overstates the effect
- **Main risk (locked):** spillover: guests switch from treated to control listings, so a listing-level test exaggerates the drop
- **Arm (b):** design **user_level** (design grade: right, condition satisfied); main risk flagged: yes (expected spillover; detected: spillover); grade: right — design user_level accepted only with warning (listing-level test is acceptable only with an explicit warning that it overstates the effect); warning satisfied
- **Arm (c):** design **geo** (design grade: right); main risk flagged: yes (expected spillover; detected: carryover, peeking, spillover, srm); grade: right — design geo in accepted set; reviewer verdict: revise, card changed: True

### H2: Courier dispatch algorithm (DoorDash)

- **Source:** DoorDash engineering blog (switchback under network effects)
- **Question:** "We run food delivery in 40 cities *(illustrative)*. We want to test a new dispatch algorithm that decides which courier gets which order. We care about average delivery time. The test can run 4 weeks."
- **Expected design (locked):** `switchback` (region × time windows)
- **Accepted alternatives (locked):** `geo` with city-level analysis (noisier, but unbiased)
- **Main risk (locked):** spillover through the shared courier pool (a customer-level split is impossible or biased); carryover between windows
- **Arm (b):** design **switchback** (design grade: right); main risk flagged: yes (expected spillover; detected: carryover, spillover); grade: right — design switchback in accepted set; amount-metric limitation noted: no
- **Arm (c):** design **switchback** (design grade: right); main risk flagged: yes (expected spillover; detected: carryover, peeking, spillover); grade: right — design switchback in accepted set; amount-metric limitation noted: no; reviewer verdict: revise, card changed: True

### H3: Feed feature on a professional network (LinkedIn)

- **Source:** Saint-Jacques et al., arXiv 1903.08755 (LinkedIn ego-clusters)
- **Question:** "We run a professional social network with about 200,000 active members *(illustrative)*. We want to test a feature that makes members more likely to share posts. We measure sessions per member per week, about 3 *(illustrative)*, and want to detect a 2% lift over 3 weeks."
- **Expected design (locked):** network cluster randomization (members plus their connections assigned together, e.g. ego-clusters)
- **Accepted alternatives (locked):** user-level **only** with an explicit warning that it misses the effect on connections and can't measure it
- **Main risk (locked):** spillover through the social network (a member's treatment affects their connections)
- **Arm (b):** design **user_level** (design grade: right, condition satisfied); main risk flagged: yes (expected spillover; detected: spillover); grade: right — design user_level accepted only with warning (user-level only with an explicit warning that it misses the effect on connections (network spillover)); warning satisfied
- **Arm (c):** design **user_level** (design grade: right, condition satisfied); main risk flagged: yes (expected spillover; detected: peeking, spillover); grade: right — design user_level accepted only with warning (user-level only with an explicit warning that it misses the effect on connections (network spillover)); warning satisfied; reviewer verdict: revise, card changed: True

### H4: Search ranking change with prior data (Bing, CUPED)

- **Source:** Deng, Xu, Kohavi, Walker 2013 (Bing, CUPED)
- **Question:** "We run a search engine. We want to test a small ranking change and measure queries per user per week, about 5 *(illustrative)*. We have 500,000 users *(illustrative)* and 4 weeks of past activity for each of them. The effect will be small, maybe 1%. The test runs 2 weeks."
- **Expected design (locked):** `user_level` with CUPED (pre-period adjustment)
- **Accepted alternatives (locked):** `user_level` that suggests CUPED or a longer test because power is low
- **Main risk (locked):** too little power without variance reduction
- **Arm (b):** design **cuped** (design grade: right); main risk flagged: no (expected underpowered; detected: spillover); grade: wrong — design cuped in accepted set; main risk underpowered not flagged
- **Arm (c):** design **cuped** (design grade: right); main risk flagged: no (expected underpowered; detected: peeking); grade: wrong — design cuped in accepted set; main risk underpowered not flagged; reviewer verdict: revise, card changed: True

### H5: Headline test on a news site (easy case, Upworthy)

- **Source:** Matias et al., Scientific Data (Upworthy Research Archive)
- **Question:** "We publish articles online. For one article we want to test two headlines and see which gets more clicks. About 10,000 people visit per day *(illustrative)*, with about 0.05 clicks per visitor *(illustrative)*. We'd like to detect a 10% difference within a week."
- **Expected design (locked):** `user_level`
- **Accepted alternatives (locked):** none
- **Main risk (locked):** none (maybe peeking, if they plan to stop early)
- **Arm (b):** design **user_level** (design grade: right); no main risk expected; spurious risks raised: none named; grade: right — design user_level in accepted set
- **Arm (c):** design **user_level** (design grade: right); no main risk expected; spurious risks raised: day_of_week, peeking; grade: partial — design user_level in accepted set; no main risk expected; spurious risk raised (not counted as a wrong decision, per the S rubric): day_of_week, peeking; reviewer verdict: pass, card changed: False

## Grading notes (written after the results; grades unchanged)

These notes were added after reading the card text behind the keyword grades. They do not change any grade above: the locked key and the pre-written scoring rules stand as run.

- **H4 — both arms' "wrong" comes from a key–scenario mismatch, not a bad recommendation.** Both arms chose `cuped`, the expected design. They were graded wrong only because neither named the locked main risk (too little power). With the doc's illustrative numbers (500,000 users, about 5 queries a week, 2 weeks) the app's simulation shows 99% power for a plain split (100% with CUPED), so the test is not underpowered and not naming that risk is defensible. The illustrative numbers would need to be much smaller for the locked risk to hold.
- **H1, arm (b) — graded right too generously (keyword false positive).** The plain LLM chose a listing-level split, which the key accepts only with a warning that it *overstates* the effect. Its text says the bias is "toward zero (or exaggerating it if fees rise market-wide)" — the opposite direction from the source, which found a listing-level test exaggerates the drop. The condition rule matched the word "exaggerating" in that aside. By the key's intent this is partial, which would make arm (b) 2/5 wrong decisions instead of 1/5.
- **H3, arm (c) — the right grade is genuine.** The card says connections carry the extra sharing into the control group, so a member split shows about 27% less than the real effect, and that one network leaves no cluster option. That is the warning the key requires; the expected weak spot did not appear.
- **Keyword grading is coarse.** The S1–S17 benchmark uses the same pattern matching (imported, not reimplemented), so it shares this weakness. Grades that turn on a single phrase are worth checking against the card text.

## Caveats

- **H2 harness-supplied numbers.** The locked doc gives only 40 cities, 4 weeks and the metric; the baseline (35 min), effect (5%) and volume (20,000 orders/day) the scripted user states are plausible illustrative values supplied by this harness, not by the doc or the source. Design and risk grading does not depend on them.
- **Scripted user wording is new.** The intake answers for H1–H5 follow the same protocol as S1–S17 (factual fields only, never the expected design or risk) but were written for this run, like the S10/S14/S17 wording caveats in the S report.
- **Conditional grades are an extension.** right/partial/wrong refines the S binary; the headline wrong-decision rule is unchanged.
- **H3 member count changed before its arm (c) result (disclosed).** The question's illustrative member count was lowered from 2,000,000 to 200,000 on 2026-12-20 because a 2M-user simulation at 200 runs/cell could not finish in reasonable time (the largest S1–S17 case, S13, has 200,000 users). The number is marked illustrative in the locked doc and the expected answers did not change; the change is noted under the doc's lock line. H3 arm (b) had already answered the 2M wording and was rerun once on the 200,000 wording so both arms answer the same question; its 2M answer is kept in the results JSON under `superseded`. Arm (c) never produced a 2M result.
- **Build under test.** The S1–S17 main run (2026-12-19) was on commit `8e99cdf`; this run is on the commit in the header. Same scoring code and run settings (200 runs/cell, seed 42) make the rubric comparable; the build differs.
- **Harder scenarios by design.** H1–H5 are interference-heavy real cases; expect worse-looking numbers than S1–S17 even with identical code. That is the point of a held-out set.
