# Spec: Experiment Flight Simulator

**Author:** Mayarak Quintero
**Date:** 2026-12-13
**Buildathon:** Fireworks Ultra-fast Buildathon, Indie track (build window Dec 14–20, due Dec 21, 1:59 AM Mexico City time)

## Pitch

A flight simulator for experiments: crash-test an A/B test design against
simulated failure scenarios before spending weeks of traffic on it.

**For:** product managers and data scientists at marketplace companies,
especially teams without a dedicated experimentation platform.

**Stack:** Python (NumPy, pandas, statsmodels), Streamlit, Nexus Auto.

## Scenario

A food-delivery marketplace tests free delivery against the current fee.
Couriers are shared within a region, which is what makes spillover realistic.
All numbers below are defaults to review and adjust.

| Parameter | Default | Why |
| --- | --- | --- |
| Treatment | $0 delivery fee vs. $2.99 | Simple, familiar marketplace lever |
| Users | 50,000 | Large enough for stable power estimates, fast to simulate |
| Regions | 20 | Enough clusters for a geo design, few enough to show its weakness |
| Time grain | Hourly slots, 2-hour switchback windows | Matches how marketplaces run switchbacks |
| Duration | 28 days | A realistic test length to "waste" in the pitch |
| Primary metric | Orders per user per week | Easy to explain to judges |
| Baseline | 0.8 orders per user per week | Placeholder; adjust to taste |
| True effect (planted) | +3% | Small enough that design choice matters |
| Guardrail | Average delivery time (minutes) | The channel through which spillover happens |
| Split | 50/50 | Default; adjustable in the app |
| Simulation runs | 500 per design × failure cell | Keeps Monte Carlo error near ±1 percentage point on rates |

## Designs

Two designs are must-haves for the Wednesday MVP; two more are added Thursday
to Saturday only after passing validation.

| Design | Randomization unit | Estimator and standard errors | Priority |
| --- | --- | --- | --- |
| User-level | Individual users, 50/50 | Difference in means, robust SEs | Must-have |
| Switchback | Region × 2-hour window | Difference in window means, SEs clustered by window | Must-have |
| Geo / cluster | Whole regions, 10 vs. 10 | Cluster-level difference in means, cluster-robust SEs with small-sample correction (t with G−1 df) | Stretch |
| CUPED (analysis option) | Same as user-level | Adjusts for each user's pre-period orders to cut variance | Stretch |

## Failure modes

Each failure mode is a separate step that alters the synthetic data, with one
setting the user can adjust.

| Failure mode | How it is simulated | Setting (default) | Priority |
| --- | --- | --- | --- |
| Spillover | Treated demand ties up shared couriers; control users in the same region see longer delivery times and order less | 30% of the treatment lift leaks to same-region control users | Must-have |
| Sample ratio mismatch | Assignment logging fails for some treatment users, skewed toward low-activity users | 5% of low-activity treatment users missing | Must-have |
| Peeking | Analyst checks daily and stops at the first p < 0.05 | Daily looks over 28 days | Must-have |
| Novelty decay | Effect starts high and fades to the true effect | Starts at 3× the true effect, half-life 5 days | Stretch |
| Carryover | Part of a switchback window's effect persists into the next window | 50% carries into one window | Stretch |

## Outputs

- Metrics per design × failure cell: bias (% of the true effect),
  false-positive rate (under a null run), power at the planted +3%, and 95%
  confidence-interval coverage.
- Heatmap: designs as rows, failure modes as columns, with a toggle between
  bias and error rate.
- Recommendation: plain English; names the design, the runtime needed, and the
  risks that remain.
- Pre-registration doc (stretch): hypothesis, primary metric, guardrail,
  randomization unit, stopping rule, analysis plan.
- Routing log panel: the model used, seconds and tokens for each agent step.

## Agent flow and Nexus routing

The agent picks only from the validated library of designs and failure modes;
it never invents a new estimator at run time.

1. **Parse** — turn the plain-English question into a structured spec (unit
   options, metric, baseline, minimum effect, traffic, duration, known risks).
   Fast open model.
2. **Plan** — choose candidate designs and the relevant failure modes, and set
   their knobs. Stronger model.
3. **Simulate** — generate the run configuration and execute 500 runs per cell
   locally in Python. Fast model (Ultra-fast) for any code it writes.
4. **Recommend** — read the results table and write the recommendation and
   pre-registration doc. Stronger model.

Every step logs the model, latency and tokens, shown in the routing log panel.

## Validation rule

A design or failure mode goes into the app only after passing these tests,
written as automated tests over 500 runs.

- **No failure, +3% effect:** bias under 5% of the true effect; 95% CI coverage
  between 93% and 97%.
- **Null effect:** false-positive rate between 4% and 6%.
- **Each failure mode moves results in the expected direction:** spillover pulls
  the user-level estimate toward zero; peeking inflates the false-positive rate;
  sample ratio mismatch is flagged by a chi-square check.

## Out of scope

- Synthetic control, diff-in-diff and staggered rollouts (pitched as next steps)
- Uploading real company data
- User accounts or saved projects
- More than one guardrail metric
- Bayesian analysis

## Demo story

A 2–3 minute video in five beats.

1. **Problem (20 s):** a PM wants to test free delivery; a bad design wastes
   4 weeks of traffic and gives the wrong answer.
2. **Flawed design (30 s):** type the question; the agent's first candidate is a
   user-level test that looks fine.
3. **Crash test (45 s):** the heatmap shows how far spillover pushes the
   user-level estimate off the true effect.
4. **Fix (30 s):** the switchback recovers the true effect; the recommendation
   states the runtime needed.
5. **Under the hood (30 s):** the routing log shows which model ran each step and
   how fast; 500 runs × 20 cells = 10,000 simulated experiments.

## Open questions

- ~~Does Nexus Auto report which model it picked for each call, or can a step
  be pinned to a model?~~ **Resolved (Dec 14):** Nexus Auto is
  OpenAI-compatible (`https://api.fireworks.ai/inference/v1`, model `"auto"`),
  and the response's `model` field names the model actually served — the
  routing log reads it directly. A step can also be pinned by passing a
  specific model ID instead of `"auto"`. See `docs/decisions/0002-nexus-auto.md`.
