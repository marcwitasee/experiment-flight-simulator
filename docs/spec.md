# Experiment Flight Simulator — one-page spec

Dec 13, 2026 · @Someone

## Pitch

A flight simulator for experiments: your users aren't independent, but standard power calculators assume they are. We show when that interference breaks your A/B test and which design survives, before you spend weeks of traffic on it.

- **For:** small and mid-size teams without experimentation staff whose users affect each other: SaaS team accounts, geo marketing, limited stock or capacity, referral features, pricing.
- **Entry:** Fireworks Ultra-fast Buildathon, Indie track. Build window Dec 14–20; due Dec 21, 1:59 AM Mexico City time.
- **Stack:** Python (NumPy, pandas, statsmodels), Streamlit, Nexus Auto.

## Scenarios

**Demo 1, delivery fee:** a food-delivery marketplace tests free delivery against the current fee. Couriers are shared within a region, which is what makes spillover realistic. All numbers below are defaults to review and adjust.

| Parameter | Default | Why |
| --- | --- | --- |
| Treatment | $0 delivery fee vs. $2.99 | Simple, familiar marketplace lever |
| Users | 50,000 | Large enough for stable power estimates, fast to simulate |
| Regions | 20 | Enough clusters for a geo design, few enough to show its weakness |
| Time grain | Day-level switchback blocks (`block_days=1`; 2-hour windows are a next step) | Days keep the demo simple and fast; 2-hour windows would match how marketplaces run switchbacks |
| Duration | 28 days | A realistic test length to "waste" in the pitch |
| Primary metric | Orders per user per week | Easy to explain to judges |
| Baseline | 0.8 orders per user per week (stored as a per-day rate, 0.8 / 7) | Stated per week by the user; intake converts to per unit per day |
| True effect (planted) | +3% | Small enough that design choice matters |
| Guardrail | Average delivery time (minutes) | The channel through which spillover happens |
| Split | 50/50 | Default; adjustable in the app |
| Simulation runs | 500 per design × failure cell | Keeps Monte Carlo error near ±1 percentage point on rates |

**Demo 2, B2B SaaS upgrades:** a SaaS product tests an upgrade offer. Teammates share seats and influence each other, so the agent randomizes by account instead of by user. This shows the agent choosing a different unit of randomization.

## Intake

A short form-filling chat turns the user's question into a fixed spec, then asks them to confirm it.

1. The LLM fills the spec fields it can from the question: change, metric, unit, baseline, traffic and smallest lift worth detecting.
2. Plain code picks the next question from the missing fields and keeps asking until every field is filled or the user says they cannot provide it; it then says it will fall back to defaults.
3. Anything still missing gets a default that is labeled as a default.
4. A confirm step shows the full spec before anything runs.

For the baseline, the user can answer 3 quick questions or upload an optional CSV (date, region\_id, user\_id, metric). `calibrate(df)` summarizes it into the same spec, and the raw rows are discarded.

## Designs

Two designs are must-haves for the Wednesday MVP; two more are added Thursday to Saturday only after passing validation.

| Design | Randomization unit | Estimator and standard errors | Priority |
| --- | --- | --- | --- |
| User-level | Individual users, 50/50 | Difference in means, robust SEs | Must-have |
| Switchback | Region × day block (`block_days`, default 1) | Difference in block means, SEs clustered by region × block | Must-have |
| Geo / cluster | Whole regions, 10 vs. 10 | Cluster-level difference in means, cluster-robust SEs with small-sample correction (t with G−1 df) | Stretch |
| CUPED (analysis option) | Same as user-level | Adjusts for each user's pre-period orders to cut variance | Stretch |

## Failure modes

Each failure mode is a separate step that alters the synthetic data, with one setting the user can adjust.

- **All run by default.** The report shows the top 2 risks first, and the user can deprioritize the rest.
- **Settings are swept, not fixed.** Each knob runs over a range (spillover 0–50%, for example), and the output is the break-even threshold where a design stops giving the right answer.
- **The agent pushes back.** If the user's preferred design is biased under their risks, the recommendation says so and names a design that survives.

| Failure mode | How it is simulated | Setting (default) | Priority |
| --- | --- | --- | --- |
| Spillover | Treated demand ties up shared couriers; control users in the same region see longer delivery times and order less | Swept 0–50% of the treatment lift leaking to same-region control users (30% as a single-run default) | Must-have |
| Sample ratio mismatch | Assignment logging fails for some treatment users, skewed toward low-activity users | 5% of low-activity treatment users missing. Shown as a guardrails note under the recommendation, not as a grid column (it breaks every design the same way) | Must-have |
| Peeking | Analyst checks repeatedly and stops at the first p < 0.05 | 7 looks over the test (default `peek_daily: 7`; daily is still selectable) | Must-have |
| Novelty decay | Effect starts high and fades to the true effect | Starts at 3× the true effect, half-life 5 days | Cut (stays a placeholder) |
| Carryover | Part of a switchback block's effect persists into the next block | 50% carries into one block; `sweep_block_days` recommends the shortest unbiased block (7 days at 0.5) | Built |

## Outputs

- **Metrics per design × failure cell:** bias (% of the true effect), false-positive rate (under a null run), power at the planted +3%, and 95% confidence-interval coverage.
- **Heatmap:** designs as rows, failure modes as columns, with a toggle between bias and error rate.
- **Recommendation:** plain English; names the design, the runtime needed, and the risks that remain.
- **Pre-registration doc (stretch):** hypothesis, primary metric, guardrail, randomization unit, stopping rule, analysis plan.
- **Routing log panel:** the model used, seconds and tokens for each agent step.

## Agent flow and Nexus routing

The core flow picks only from the validated library of designs and failure modes. A red team agent then stress-tests the chosen design, and it is where Nexus model routing does the most visible work.

**Core flow**

1. **Intake:** a fast model fills the spec through the intake chat above.
2. **Plan:** a stronger model chooses candidate designs and failure modes.
3. **Simulate:** 500 runs per cell, locally in Python.
4. **Recommend:** a stronger model writes the recommendation and the pre-registration doc.

**Red team agent**

1. A strong model proposes 5–10 ways the chosen design could fail, for example delivery backlogs lasting longer than the switchback window.
2. Fast models write each attack as a plug-in simulation module, in parallel.
3. Each module runs through the validation rule below automatically; a module that fails is sent back for a retry.
4. Valid attacks run against every design and are ranked by the damage they do.
5. Fast models re-tune design parameters, such as the switchback window or cluster size, until a design survives.

Every step logs the model, latency and tokens in the routing log panel. The demo also shows a timing comparison of Ultra-fast against standard models for the parallel attack-writing step.

## Validation rule

A design or failure mode goes into the app only after passing these tests, written as automated tests over 500 runs.

- **No failure, +3% effect:** bias under 5% of the true effect; 95% CI coverage between 93% and 97%.
- **Null effect:** false-positive rate between 3% and 7% (500-run Monte Carlo noise is about ±1 point, so the band is 5% ± 2 SE).
- **Each failure mode moves results in the expected direction:** spillover pulls the user-level estimate toward zero; peeking inflates the false-positive rate; sample ratio mismatch is flagged by a chi-square check.

## Evaluation

The submission shows three kinds of evidence: the engine matches known math, the agent reads questions correctly, and the system makes fewer wrong calls than standard practice.

| Check | What it shows | Scores |
| --- | --- | --- |
| Engine vs. known math | Simulated power matches the analytic formula; geo precision loss matches the design effect; failure modes move results as expected | Pass/fail in CI |
| Agent benchmark | 15–20 plain-English scenarios, including traps such as asking for a user-level test under heavy spillover | Field extraction accuracy, right recommendation, cost and speed per model |
| Baseline comparison | Same scenarios run by (a) a power calculator plus a user-level test, (b) a plain LLM with no simulation, and (c) our system | Right design, wrong-decision rate (headline), duration error |

The answer key is hand-labeled before any arm runs, and it includes easy cases where default practice is correct.

## Out of scope

- Synthetic control, diff-in-diff and staggered rollouts (pitched as next steps)
- Storing real company data (an uploaded CSV is summarized, then the raw rows are discarded)
- User accounts or saved projects
- More than one guardrail metric
- Bayesian analysis

**Next steps (pitched, not built):** chat history, an experiments log of past tests, automatic predicted-vs-actual recalibration, 2-hour switchback windows, and hand-built novelty decay.

## Demo story

A 2–3 minute video in five beats.

1. **Problem (20 s):** a PM wants to test free delivery; a bad design wastes 4 weeks of traffic and gives the wrong answer.
2. **Flawed design (30 s):** type the question; the agent's first candidate is a user-level test that looks fine.
3. **Crash test (45 s):** the heatmap shows how far spillover pushes the user-level estimate off the true effect.
4. **Fix (30 s):** the switchback recovers the true effect; the recommendation states the runtime needed.
5. **Under the hood (30 s):** the red team agent attacks the switchback, and the routing log shows which model ran each step and how much faster Ultra-fast is.
