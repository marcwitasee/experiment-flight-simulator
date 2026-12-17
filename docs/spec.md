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
| Time grain | Day-level switchback blocks (`block_days=1` in the grid; block lengths 1, 2, 3 and 7 days are swept; 2-hour windows are a next step) | Days keep the demo simple and fast; 2-hour windows would match how marketplaces run switchbacks |
| Duration | 28 days | A realistic test length to "waste" in the pitch |
| Primary metric | Orders per user per week | Easy to explain to judges |
| Baseline | 0.8 orders per user per week (stored as a per-day rate, 0.8 / 7) | Stated per week by the user; intake converts to per unit per day |
| True effect (planted) | +3% | Small enough that design choice matters |
| Guardrail | Average delivery time (minutes) | The channel through which spillover happens |
| Split | 50/50 | Fixed default in the app (not user-editable) |
| Simulation runs | 200 per design × failure cell in the app; 500 in validation and contract tests | 200 keeps the interactive grid fast; 500 keeps Monte Carlo error near ±1 percentage point on rates |

**Demo 2, B2B SaaS upgrades:** a SaaS product tests an upgrade offer. Teammates share seats and influence each other, so the agent randomizes by account instead of by user. This shows the agent choosing a different unit of randomization.

## Intake

A short chat collects facts about the business and the test, then asks the user
to confirm them. It does not ask the user to choose a design, a failure mode or
a failure intensity.

1. The LLM interviews the user and fills business facts: change, metric, unit,
   baseline and its period, smallest lift worth detecting, duration, and the
   facts that decide which designs are feasible:
   - `interference` — what users share that lets one user's treatment affect
     another (`none`, `shared_supply`, `social_ties`, `shared_account`,
     `shared_location`);
   - `target_level` — the finest level the change can be assigned at (`user`,
     `account`, `location`, `everyone`), recorded as the finest level the user
     says is possible;
   - `n_users`, `n_groups`, `group_label`, `group_size` — counts at those
     levels. `n_groups` and `group_label` are required only when interference
     is not `none` or the target is not `user`; `group_size` is optional.
2. The model never recommends, ranks or promises a design. If the user asks
   what to do, it says the simulation will compare designs and moves on.
3. Plain code validates and coerces every value, tracks missing and declined
   fields, flags contradictions (including inconsistent `n_users` /
   `n_groups` / `group_size` counts), and labels defaults. A declined
   `interference` is treated as unknown (conservative), never as `none`.
4. Failure intensities (`spillover_leak`, `peek_daily`, `carryover`, ...) are
   never asked. They stay labeled engine defaults and are swept by the
   simulation (see Failure modes).
5. A confirm step shows the full setup before anything runs.

CSV calibration (`calibrate(df)`) is a stretch item and is not built.

## Designs

Two designs are must-haves for the Wednesday MVP; two more are added Thursday to Saturday only after passing validation.

| Design | Randomization unit | Estimator and standard errors | Priority |
| --- | --- | --- | --- |
| User-level | Individual users, 50/50 | Difference in means, robust SEs | Must-have |
| Switchback | Region × day block (`block_days`, default 1) | Difference in block means, SEs clustered by region × block | Must-have |
| Geo / cluster | Whole regions, 10 vs. 10 | Cluster-level difference in means, cluster-robust SEs with small-sample correction (t with G−1 df) | Stretch |
| CUPED (analysis option) | Same as user-level | Adjusts for each user's pre-period orders to cut variance | Stretch |

## Failure modes

Each failure mode is a separate step that alters the synthetic data.

- **Plan decides which apply.** The Plan step (below) picks the failure modes
  that fit the facts, including risks the user did not mention; `none` is
  always kept as the no-failure reference. The report gives the reason for each
  failure mode included or left out.
- **Intensities are swept, never asked.** Each chosen failure mode is swept
  over its fixed range, and the output is the break-even threshold where a
  design stops giving the right answer. The grid cell itself runs at the
  default intensity, and the sweep reuses that grid row for the default point.
- **Block length is tested, not chosen.** When switchback is in the plan, its
  carryover bias is swept over 1, 2, 3 and 7-day blocks; the shortest unbiased
  block length (or a washout note) is recommended.
- **The agent pushes back.** If the standard-practice design is biased under
  the risks, the recommendation says so in plain language and names a design
  that survives.

| Failure mode | How it is simulated | Setting (default) | Priority |
| --- | --- | --- | --- |
| Spillover | Treated demand ties up shared couriers; control users in the same region see longer delivery times and order less | Swept 5–50% of the treatment lift leaking to same-region control users (30% default); chosen by Plan when users share a resource | Must-have |
| Sample ratio mismatch | Assignment logging fails for some treatment users, skewed toward low-activity users | 5% of low-activity treatment users missing. Plan may choose it when some treated users cannot get the change; otherwise shown as a guardrails bar/note, not a grid column (it breaks every design the same way) | Must-have |
| Peeking | Analyst checks repeatedly and stops at the first p < 0.05 | Swept 2–28 looks over the test (7 looks default); chosen by Plan when results will be read mid-flight | Must-have |
| Novelty decay | Effect starts high and fades to the true effect | Starts at 3× the true effect, half-life 5 days | Cut (stays a placeholder) |
| Carryover | Part of a switchback block's effect persists into the next block | Swept 25–75% of the effect lingering (50% default); block length swept 1/2/3/7 days; chosen by Plan for habit-forming, promo or pricing changes | Built |

## Outputs

- **Metrics per design × failure cell:** bias (% of the true effect), false-positive rate (under a null run), power at the planted +3%, and 95% confidence-interval coverage.
- **Design × failure matrix:** rows are designs, columns are the planned failure modes, with plain labels. Each cell states in plain words what happens (for example "Breaks at typical levels — ~27% low", "Holds up at every level tested") and is coloured red (fails at mild or typical strength), amber (only breaks when the problem is severe), green (holds across the tested range) or grey (couldn't simulate). When `srm` is planned it is shown as one red full-width bar under the matrix instead of a column; otherwise the SRM guardrail note sits under the recommendation.
- **See the math (collapsed):** the plan rationale and notes, the metrics, the failure-intensity sweep tables and the switchback block-length table.
- **Recommendation:** plain English, at the top of the results page; names the design in plain words, the runtime needed, and the risks that remain. It follows the step rules in `docs/benchmark-scenarios.md` (R0, R3, R4, R7, R8, R10, R11, R12) and avoids jargon.
- **Pre-registration doc (stretch):** hypothesis, primary metric, guardrail, randomization unit, stopping rule, analysis plan.
- **Routing log panel:** the model used, seconds and tokens for each agent step (Intake Parse, Plan, Simulate, sweeps, Recommend).

## Agent flow and Nexus routing

The core flow picks only from the validated library of designs and failure modes. A red team agent then stress-tests the chosen design, and it is where Nexus model routing does the most visible work.

**Core flow**

1. **Intake:** a fast model interviews the user and collects business facts through the intake chat above. It never recommends a design.
2. **Plan:** a model chooses candidate designs and failure modes from the validated library, with a reason for each included and left-out failure mode. Plain code validates feasibility only (user_level only when the change can be assigned per user; switchback needs at least 2 groups; geo and CUPED only when their plug-ins exist), keeps `none`, sets the preferred (standard-practice) design, and falls back to deterministic facts-to-design rules if the model call fails. Plan sets no intensities and no block length.
3. **Simulate:** 200 runs per cell in the app (500 in validation and tests), locally in Python. Every planned failure mode with an intensity range is swept over that range, and when switchback is planned, block lengths 1, 2, 3 and 7 days are swept. Stages run in parallel worker processes.
4. **Recommend:** a model writes the plain-language recommendation, using the results, the plan rationale, the sweep summary and the block-length sweep.

**Red team agent**

1. A strong model proposes 5–10 ways the chosen design could fail, for example delivery backlogs lasting longer than the switchback window.
2. Fast models write each attack as a plug-in simulation module, in parallel.
3. Each module runs through the validation rule below automatically; a module that fails is sent back for a retry.
4. Valid attacks run against every design and are ranked by the damage they do.
5. Fast models re-tune design parameters, such as the switchback window or cluster size, until a design survives.

Every step logs the model, latency and tokens in the routing log panel. Nexus Auto does not expose per-call model choice, so a controlled comparison is not possible; the routing log shows which model Nexus Auto served for each step, and the red team shows an observational per-served-model timing table for the attack-writing step.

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

**Open items:** per-transaction baseline period (a per-transaction metric still defaults to a weekly period; deferred), a hard cap on `n_users` size, real geo/cluster and CUPED designs (currently gated out), and the red team agent (in progress).

**Next steps (pitched, not built):** chat history, an experiments log of past tests, automatic predicted-vs-actual recalibration, 2-hour switchback windows, and hand-built novelty decay.

## Demo story

A 2–3 minute video in five beats.

1. **Problem (20 s):** a PM wants to test free delivery; a bad design wastes 4 weeks of traffic and gives the wrong answer.
2. **Flawed design (30 s):** type the question; the agent's first candidate is a user-level test that looks fine.
3. **Crash test (45 s):** the matrix shows that splitting customers 50/50 underestimates the lift by about a quarter when couriers are shared.
4. **Fix (30 s):** the switchback recovers the true effect; the recommendation states the runtime needed.
5. **Under the hood (30 s):** the red team agent attacks the switchback, and the routing log shows which model Nexus Auto served for each step, with seconds and tokens; the red team also shows an observational per-served-model timing table for the attack-writing step.
