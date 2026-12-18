# Published marketplace cases: interference and switchback / cluster designs

Evaluation part 2 (optional) — a short, qualitative slide for the submission and
demo. Six published write-ups from ride-hailing, delivery, travel, social and
marketplace teams on why user-level A/B tests break in connected systems, and
what switchback, cluster and variance-reduction designs do about it.

Only sources that were actually found and checked are cited; numbers are quoted
from the abstracts or summaries linked in **Sources**. Where a publisher page
blocked automated retrieval (DoorDash careers, Etsy, INFORMS, Medium), the
details were verified from the arXiv/RePEc record, author pages, or faithful
summaries — noted per case. Nothing here is invented, and anything that is our
interpretation is marked *maps to*.

---

## 1. DoorDash — switchback tests for dispatch

- **Company / context.** DoorDash's Dispatch team works on a three-sided
  marketplace (consumers, dashers, merchants). Products like assignment,
  batching and pricing are systemic, so conventional user-level A/B tests are
  often ineffective because of network effects.
- **What they measured or learned.** They alternate treatment and control
  within regions over time ("switchback") instead of splitting users. A 2019
  follow-up showed that switchback observations are correlated within
  region-time clusters: plain OLS underestimates the standard error and the
  false-positive rate can be "as high as 0.6". Cluster-robust standard errors
  (validated with cluster-bootstrap simulations, not a new field experiment)
  restore nominal coverage, and adding market fixed effects improves power.
- **Interference / switchback lesson.** Interference makes user-level tests
  measure the leak as much as the effect; time-based regional switching is the
  design fix, and the *analysis* must respect the cluster structure or it
  invents false wins.
- **Maps to our simulator.** `geo` / `switchback` (region and time-block
  randomization), `spillover` (why user-level fails), `carryover` (what can
  linger between switchback blocks), and the false-positive / CI-coverage
  checks (a naive SE behaves like inflated FPR).
- **Demo-slide takeaway.** *In a dispatch marketplace, randomize regions over
  time and cluster your standard errors — otherwise the analysis itself
  invents wins.*

## 2. Airbnb — cluster randomization removes interference bias

- **Company / context.** Airbnb ran a pricing meta-experiment on a platform
  fee increase, randomly assigning whole pricing experiments to either
  individual-level (Bernoulli) or cluster randomization, where clusters were
  built from listings that interact.
- **What they measured or learned.** The two designs disagreed: the arXiv
  version (2020) attributes **32.60%** of the Bernoulli estimate to
  interference bias; the published *Management Science* version (2025) says
  **at least 20%** of the individual-level estimate reflected interference
  bias, which cluster randomization removed. Suggestive results point to
  stronger seller-side bias in demand-constrained regions and better
  performance with higher-quality clusters.
- **Interference / switchback lesson.** In a two-sided marketplace, treating
  some sellers changes the prices and choices that control sellers face, so a
  user-level estimate is biased; cluster randomization is an effective fix,
  provided the clusters are good.
- **Maps to our simulator.** `geo` (whole-cluster assignment) vs `user_level`
  under `spillover`; our geo design-effect tests check the precision cost of
  fewer independent clusters, and this paper shows the bias it removes.
- **Demo-slide takeaway.** *When sellers respond to each other, a user-level
  price test measures interference as much as your change; cluster
  randomization removes it.*

## 3. LinkedIn — an A/B test of A/B tests to detect interference

- **Company / context.** LinkedIn's experimentation team studied
  interference ("network effects") in social-network A/B tests, where treating
  one member can affect untreated connections.
- **What they measured or learned.** They partitioned the graph into 10,000
  clusters and ran two experiments in parallel: one randomizing members
  individually, one randomizing whole clusters. A Hausman-style comparison of
  the two estimates tests for interference. In their real LinkedIn example
  the cluster-level effect was **0.81** vs **0.24** at the individual level,
  suggesting network effects; some simulations evaluated the clustering.
- **Interference / switchback lesson.** You do not need to know the
  interference graph in advance to detect it: compare a user-level and a
  cluster-level estimate of the same change. A gap is evidence of spillover.
- **Maps to our simulator.** `user_level` vs `geo` under `spillover`; the
  simulator is effectively a controlled version of this comparison, and the
  same logic underpins our red-team and benchmark checks. (LinkedIn is a
  social network rather than a marketplace, but the design comparison
  transfers.)
- **Demo-slide takeaway.** *Run the same change user-level and cluster-level;
  if they disagree, you are measuring spillover.*

## 4. Lyft — time splits, region splits and surrogacy

- **Company / context.** Lyft's experimentation team works on a ride-sharing
  marketplace with network effects, temporal and spatial dynamism, and
  multiple business lines.
- **What they measured or learned.** Their "Challenges in Experimentation"
  write-up (2022, summarized by InfoQ) describes adding **time split** tests
  (an area gets one experience for a period — a switchback) and **region
  split** tests, plus synthetic control and residualization for variance
  reduction, multiple-comparison correction, and guided hypothesis workflows.
  A later post by Amber Wang and Yoonji Kim uses switchback experiments to
  validate a first-stage model and region-split experiments (with a
  forward-selection rule for choosing regions) to validate the combined
  long-term effect. Neither post reports empirical effect sizes.
- **Interference / switchback lesson.** Ride-hailing teams reach for time and
  region splits precisely because a user-level split leaks between riders and
  drivers; long-term marketplace effects also need designs that respect that
  coupling.
- **Maps to our simulator.** `switchback` (time splits) and `geo` (region
  splits) under `spillover`; `carryover` is the risk when time splits are too
  short; residualization is the same idea as our `cuped` design.
- **Demo-slide takeaway.** *Ride-hailing teams use time splits and region
  splits because a user-level split leaks between riders and drivers.*

## 5. Instacart — variance reduction below the randomization grain

- **Company / context.** Instacart's dispatch matches orders to shoppers
  globally. Randomizing individual orders contaminates control orders, so
  teams randomize at the region level, often with a daily switchback.
- **What they measured or learned.** Few independent region-days means low
  power (powered experiments can take months). Standard region-day CUPED
  reduced variance by only "up to 10%". Their fix keeps region-level
  randomization but builds the CUPED covariate at the order grain — a
  gradient-boosted model predicts late delivery from pre-treatment features,
  and the predictions are aggregated to region-day — which reduced variance
  by **18–40%** and cut runtimes by about **one-third** on average. They also
  run a placebo test on the aggregated prediction to confirm treatment did
  not contaminate the covariate.
- **Interference / switchback lesson.** Coarse randomization plus a
  finer-grain pre-period covariate can recover much of the lost power, and
  the covariate itself must be checked to be treatment-free.
- **Maps to our simulator.** `switchback` and `geo` (why region-level
  randomization is needed) plus `cuped` (variance reduction from a
  pre-treatment covariate); our engine-level test that `pre_outcome` is
  unaffected by treatment is the same placebo idea at user level.
- **Demo-slide takeaway.** *When you can only randomize whole regions, CUPED
  with a finer-grain covariate recovers much of the power — but placebo-test
  the covariate.*

## 6. Etsy — the collective impact of overlapping experiments

- **Company / context.** Etsy studied how many overlapping A/B tests combine
  when treatments interact, since individual marginal wins may not add up to
  the real total impact (their example: two orange design changes each do well
  alone but together make a cart icon harder to spot).
- **What they measured or learned.** They run quarterly **persistent
  experiments**: a small traffic share is held out from all tests, and at
  quarter's end half receives every adopted change for several weeks while
  the other half stays on the old experience, measuring the aggregate
  incremental effect directly. The public summary reports the design, not
  effect sizes.
- **Interference / switchback lesson.** Interference is not only spatial
  between users — simultaneous experiments can interact and erode each
  other's measured impact. A persistent holdout is the practical way to
  measure the combined effect.
- **Maps to our simulator.** This is an honest gap rather than a direct
  match: our `spillover` models treated-to-control leakage, and `peeking` /
  `SRM` are other failure modes, but overlapping-experiment interaction and
  holdouts are not simulated. It motivates future work on multi-experiment
  interference.
- **Demo-slide takeaway.** *Overlapping experiments can add up to less than
  the sum of their wins; a persistent holdout measures the combined impact.*

---

## What the cases collectively say

1. **User-level splits break in connected systems** (DoorDash, Airbnb, Lyft,
   Instacart, LinkedIn): the control group is contaminated by the treatment.
2. **The fixes are structural** — cluster randomization (`geo`), switching
   whole regions over time (`switchback`), and respecting the dependence in
   the standard errors (DoorDash).
3. **Variance reduction is the power lever** once the randomization grain is
   coarse (Instacart, Lyft residualization), which is exactly the role of
   `cuped` in our simulator.
4. **Overlapping effects need their own measurement** (Etsy), a gap our
   simulator does not yet cover.

## Sources

- DoorDash, D. Kastelman & R. Ramesh, "Switchback Tests and Randomized
  Experimentation Under Network Effects at DoorDash" (Feb 2018):
  https://careersatdoordash.com/blog/switchback-tests-and-randomized-experimentation-under-network-effects-at-doordash/
  — details verified via the Machine Learning Times repost
  (https://www.predictiveanalyticsworld.com/machinelearningtimes/switchback-tests-and-randomized-experimentation-under-network-effects-at-doordash/11831/)
  and a reading summary
  (https://afairless.github.io/read_post/2021-02-08-switchback-tests/);
  the original page returned 403.
- DoorDash, Y. Tang & C. Huang, "Analyzing Switchback Experiments by Cluster
  Robust Standard Error to Prevent False Positive Results" (Sep 11, 2019):
  https://doordash.engineering/2019/09/11/cluster-robust-standard-error-in-switchback-experiments/
  (redirects to
  https://careersatdoordash.com/blog/cluster-robust-standard-error-in-switchback-experiments/).
- Airbnb, D. Holtz, F. Lobel, R. Lobel, I. Liskovich & S. Aral, "Reducing
  Interference Bias in Online Marketplace Pricing Experiments" (arXiv 2020):
  https://arxiv.org/abs/2004.12489
  — published as "Reducing Interference Bias in Online Marketplace
  Experiments Using Cluster Randomization: Evidence from a Pricing
  Meta-experiment on Airbnb", *Management Science* 71(1), 2025, pp. 390–406:
  https://pubsonline.informs.org/doi/full/10.1287/mnsc.2020.01157
  (abstract and metadata verified via
  https://ideas.repec.org/a/inm/ormnsc/v71y2025i1p390-406.html).
- LinkedIn, G. Saint-Jacques, "Detecting interference: An A/B test of A/B
  tests" (Jun 5, 2019):
  https://www.linkedin.com/blog/engineering/ab-testing-experimentation/detecting-interference-an-a-b-test-of-a-b-tests
- Lyft, "Challenges in Experimentation" (2022):
  https://eng.lyft.com/challenges-in-experimentation-be9ab98a7ef4
  — summarized by InfoQ, V. Veloso, "How Lyft Is Improving Their Experiments
  beyond A/B Testing" (May 31, 2022):
  https://www.infoq.com/news/2022/05/lyft-improving-experiments/
  and a summary at https://devblogs.sh/posts/challenges-in-experimentation.
- Lyft, A. Wang & Y. Kim, "Beyond A/B Testing: Using Surrogacy and
  Region-Splits to Measure Long-Term Effects in Marketplaces":
  https://eng.lyft.com/beyond-a-b-testing-using-surrogacy-and-region-splits-to-measure-long-term-effects-in-marketplaces-9cb06d628f2d
  — full text read via the mirror
  https://tool.lu/en_US/article/7L8/preview (original returned 403).
- Instacart, T. Drerup, "Variance Reduction Below the Randomization Grain"
  (Jul 1, 2026):
  https://tech.instacart.com/variance-reduction-below-the-randomization-grain-31719f87a7d2
  — Medium returned a CAPTCHA; details verified via faithful summaries at
  https://effectsize.io/cases/variance-reduction-below-the-randomization-grain/
  and
  https://techprufer.com/blogs/instacart/post/instacart-variance-reduction-below-the-randomization-grain.
- Etsy, S. Shao & C. Burke, "Understanding the collective impact of
  experiments" (Code as Craft, 2022):
  https://www.etsy.com/codeascraft/understanding-the-collective-impact-of-experiments
  — Etsy returned 403; details verified via
  https://effectsize.io/cases/understanding-the-collective-impact-of-experiments/
  and the author's publication page
  https://stephaneshao.github.io/publication/codeascraft_03_persistent_exps/.
