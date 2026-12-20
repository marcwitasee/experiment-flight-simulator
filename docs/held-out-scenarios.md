# Held-out scenarios (H1–H5): real published experiments

Draft for Mayarak's review, 2026-12-19. These are **not** used to tune prompts or rules.
Label them (expected design, accepted alternatives, main risk) **before** running the app on them,
then run each once and report the results separately from S1–S17.

Each case is based on a real published experiment. The **design and outcome come from the source**.
Numbers marked *(illustrative)* are plausible values filled in so the app can run; the sources
don't give them. Open every source and check the "From the source" line before using a case.

---

### H1: Marketplace fee change where listings compete (Airbnb)
**Question:** "We run a short-term rental marketplace with about 100,000 active listings in about 500 local markets *(illustrative)*. We want to test raising the guest fee on some listings to see how bookings change. Listings get about 0.8 bookings per week *(illustrative)*. We'd like to detect a 3% change in bookings over 4 weeks."
**Facts for follow-ups:** guests compare listings in the same market before booking; hosts in a market watch each other's prices; the fee can be set per listing.
**Expected design:** cluster randomization (whole markets or groups of competing listings), i.e. `geo` with cluster = market
**Accepted alternatives:** none at the design level; listing-level test is acceptable **only** with an explicit warning that it overstates the effect
**Main risk:** spillover: guests switch from treated to control listings, so a listing-level test exaggerates the drop
**From the source:** Airbnb ran a meta-experiment randomizing listings to listing-level vs cluster randomization for a guest-fee change. Listing-level showed −0.207 bookings per listing; about **32.6%** of that estimate was interference bias. ([Holtz et al., Management Science](https://pubsonline.informs.org/doi/pdf/10.1287/mnsc.2020.01157), [arXiv 2004.12489](https://arxiv.org/pdf/2004.12489))

### H2: Courier dispatch algorithm (DoorDash)
**Question:** "We run food delivery in 40 cities *(illustrative)*. We want to test a new dispatch algorithm that decides which courier gets which order. We care about average delivery time. The test can run 4 weeks."
**Facts for follow-ups:** all orders in a city share the same pool of couriers; the algorithm can be switched on or off per city and per time window, not per customer.
**Expected design:** `switchback` (region × time windows)
**Accepted alternatives:** `geo` with city-level analysis (noisier, but unbiased)
**Main risk:** spillover through the shared courier pool (a customer-level split is impossible or biased); carryover between windows
**Note:** delivery time is an amount metric; the app's MVP simulates counts only. Grade on design and risk; note if the app flags the metric limitation.
**From the source:** DoorDash's dispatch team uses switchback tests because simple A/B tests are ineffective under network effects; regions are switched between treatment and control over time. ([DoorDash: Switchback tests and randomized experimentation under network effects](https://medium.com/@DoorDash/switchback-tests-and-randomized-experimentation-under-network-effects-at-doordash-f1d938ab7c2a), [summary](https://predictiveanalyticsworld.com/machinelearningtimes/switchback-tests-and-randomized-experimentation-under-network-effects-at-doordash/11831))

### H3: Feed feature on a professional network (LinkedIn)
**Question:** "We run a professional social network with about 200,000 active members *(illustrative)*. We want to test a feature that makes members more likely to share posts. We measure sessions per member per week, about 3 *(illustrative)*, and want to detect a 2% lift over 3 weeks."
**Facts for follow-ups:** when a member shares more, their connections see more posts and come back more; members are connected to each other, not grouped by city or account.
**Expected design:** network cluster randomization (members plus their connections assigned together, e.g. ego-clusters)
**Accepted alternatives:** user-level **only** with an explicit warning that it misses the effect on connections and can't measure it
**Main risk:** spillover through the social network (a member's treatment affects their connections)
**Known app limitation:** the app has no network-cluster design and drops geo for social ties, so it will likely answer user-level. Count it as right only if it warns about network effects.
**From the source:** LinkedIn's ego-cluster design randomizes a focal member and their connections together to measure network effects that a Bernoulli (user-level) test would bias. ([Saint-Jacques et al., arXiv 1903.08755](https://arxiv.org/abs/1903.08755v1))

### H4: Search ranking change with prior data (Bing, CUPED)
**Question:** "We run a search engine. We want to test a small ranking change and measure queries per user per week, about 5 *(illustrative)*. We have 500,000 users *(illustrative)* and 4 weeks of past activity for each of them. The effect will be small, maybe 1%. The test runs 2 weeks."
**Facts for follow-ups:** users don't affect each other; we have each user's query count from the 4 weeks before the test.
**Expected design:** `user_level` with CUPED (pre-period adjustment)
**Accepted alternatives:** `user_level` that suggests CUPED or a longer test because power is low
**Main risk:** too little power without variance reduction
**From the source:** CUPED was applied to key business metrics at Bing and reduced variance by about **50%**: the same power with half the users or half the time. ([Deng, Xu, Kohavi, Walker 2013](https://exp-platform.com/cuped/))

### H5: Headline test on a news site (easy case, Upworthy)
**Question:** "We publish articles online. For one article we want to test two headlines and see which gets more clicks. About 10,000 people visit per day *(illustrative)*, with about 0.05 clicks per visitor *(illustrative)*. We'd like to detect a 10% difference within a week."
**Facts for follow-ups:** each visitor sees one headline; visitors don't affect each other; nothing carries over.
**Expected design:** `user_level`
**Accepted alternatives:** none
**Main risk:** none (maybe peeking, if they plan to stop early)
**From the source:** the Upworthy Research Archive contains 32,487 real headline A/B tests randomized per visitor. ([Matias et al., Scientific Data, Upworthy Research Archive](https://www.nature.com/articles/s41597-021-00934-7))

---

## How to report
- Separate table from S1–S17: case · source · expected · app answer · right/partial/wrong · reason.
- Say plainly: written from published cases, labeled before running, not used for tuning, run once.
- Expected weak spots (state them, don't hide them): H3 (no network design), H2 (amount metric).

---
**LOCKED by Mayarak on 2026-12-20 11:18 AM (Mexico City), before any run. Expected answers must not change after results are seen.**

*Change after lock, 2026-12-20: H3's illustrative member count was lowered from 2,000,000 to 200,000 so the simulation can finish (a 2M-user run at 200 runs per test case did not finish in reasonable time). Expected answers unchanged. H3 arm (b) had already answered the 2M wording and is rerun once on the new wording; arm (c) had produced no result.*
