# Preflight Lab — build plan

Dec 13, 2026 · @Someone

Two builders, 5 hours each per day in separate shifts, ship a working MVP by Wednesday and submit by Dec 20, 2026 evening (deadline Dec 21, 1:59 AM Mexico City time). This is the original plan; for the final build see `docs/spec.md` and `README.md`.

## Roles and hours

The split follows skills: the stats lead owns everything whose correctness depends on statistics; the eng lead owns everything that runs, routes and renders.

| Role | Who | Owns | Hours |
| --- | --- | --- | --- |
| Stats lead | Wife (data scientist) | Synthetic data, designs, failure modes, Monte Carlo metrics, statistical tests, demo narrative | 5 h/day, Mon–Sat; \~2 h Sun |
| Eng lead | Husband (software engineer) | Repo and CI, Nexus setup, agent layer, routing log, Streamlit UI, deployment, video capture | 5 h/day, Mon–Sat; \~2 h Sun |

- Total: about 60 person-hours by Saturday, enough for the full version (4 designs, 3 hand-built failure modes, plus the red team agent).
- Shifts don't overlap, so the interface contract and the handoff log below carry the coordination.
- Both register individually with the email tied to each Nexus account.

## Interface contract

Agree on this one function signature Monday morning; then each person builds against it without waiting for the other. The eng lead ships a stub returning fake rows in this exact shape on Day 1; the stats lead's real engine replaces it on Day 2. **The canonical, up-to-date contract is [`docs/interface-contract.md`](interface-contract.md)** (it adds `pre_days`, `sd_estimate`, `note`, and the sweep layers); the Monday sketch is kept here for history:

```python
def run_simulation(spec: dict, designs: list[str], failures: list[str],
                   n_runs: int = 500, seed: int = 42) -> pd.DataFrame:
    """One row per (design, failure) cell."""

# spec keys: n_users, n_regions, days, baseline, true_effect, split,
#            spillover_leak, srm_loss, peek_daily, novelty_mult,
#            novelty_half_life, carryover, block_days, metric_type, pre_days
# designs:   'user_level' | 'switchback' | 'geo' | 'cuped'
# failures:  'none' | 'spillover' | 'srm' | 'peeking' | 'novelty' | 'carryover'

# Returned columns:
# design, failure, n_runs, true_effect, mean_estimate, bias_pct,
# false_positive_rate, power, ci_coverage, sd_estimate, runtime_s, note
```

- Changing the contract needs a line in the handoff log and the other person's OK at the next handoff.

Two plug-in rules for the Mon–Wed core let the red team's AI-written modules be validated automatically:

1. Every design and every failure mode is a plug-in module with one fixed function signature.
2. The validation test (recovers the true effect with no failure, about 5% false positives under the null) is a function that can be called on any module.

## Day-by-day schedule

The MVP (2 designs, 3 failure modes) is live Wednesday; Thursday to Saturday add the stretch items one at a time, each only after its tests pass. Saturday noon is feature freeze.

| Day | Stats lead (5 h) | Eng lead (5 h) | End-of-day checkpoint |
| --- | --- | --- | --- |
| Mon Dec 14 | Synthetic data generator; user-level and switchback estimators; tests for no-failure and null cases | Repo, CI running pytest, Nexus install at kickoff; stub `run_simulation`; Streamlit skeleton; routing-log wrapper; check the Nexus API docs for per-call model selection and routing | Both designs pass validation; app shows stub results |
| Tue Dec 15 | Spillover, SRM and peeking failure modes with tests; Monte Carlo loop and metrics; analytic power check; post daily challenge | Agent step 1 (question → spec JSON, schema-checked) and step 4 (recommendation); swap stub for real engine | One question runs end to end in the terminal |
| Wed Dec 16 | Audit numbers; write 15–20 benchmark scenarios with hand-labeled expected spec and design (5 are the golden set); speed up runs (vectorize) | Heatmap, recommendation and routing-log panels; deploy to Streamlit Cloud; run golden set | **MVP live** at a public URL |
| Thu Dec 17 | Geo/cluster design with small-sample correction; tests incl. design-effect check | Agent step 2 (plan designs and failures); error handling; benchmark scorer; red team agent loop with parallel fast-model calls | Geo design passes tests |
| Fri Dec 18 | CUPED; tests; red team validation gate and attack-damage scoring | Baseline comparison runs; red team retries, routing log UI and timing comparison; pre-registration download; caching if time; attend 11:00 AM showcase and submission walkthrough | 4 designs × 3 failure modes pass tests; red team runs end to end |
| Sat Dec 19 | Final numbers audit; README methods and evaluation results; demo script | UI polish, then freeze at noon; bug fixes; final deploy; screen recordings | Demo footage recorded |
| Sun Dec 20 | \~2 h: narrate and review video | \~2 h: edit video; submit on HackerSquad | **Submitted** by Sunday evening |

- Daily challenges: post each day Dec 15–19 (about 20 minutes) to unlock Ultra-fast; whoever is on shift at 11:00 AM local time takes it.

## Testing plan

Three layers of tests, all run in CI on every push; nothing reaches the deployed app with a red build.

| Layer | Owner | What it checks | Pass rule |
| --- | --- | --- | --- |
| Statistical | Stats lead | Each design × failure cell, fixed seeds, 500 runs | No failure: bias < 5% of true effect, CI coverage 93–97%. Null: false-positive rate 3–7%. Each failure moves results in the expected direction |
| Agent | Eng lead | The 5 golden questions | Spec JSON has every required field; recommendation names the expected design |
| End to end | Whoever starts the shift | Golden question 1 in the deployed app | The crash test renders (on Community Cloud the full run takes ~2–3 minutes) |

- Start every shift with the end-to-end check, so a break from the last shift is caught before new work begins.
- Speed target for the demo: the default grid finishes in under 30 seconds (the real 200-run grid takes ~2–3 minutes on Community Cloud; the demo video time-lapses the wait).

## Evaluation

The submission shows three kinds of evidence: the engine matches known statistics, the agent reads questions correctly, and the system makes fewer wrong calls than standard practice. Parts 1, 3 and 4 are in scope; part 2 is optional.

### 1. Stats engine vs known math (required, in CI)

Owner: stats lead. These extend the Statistical test layer above.

- No failure: every design recovers the +3% true effect, and the false-positive rate is about 5% under the null.
- Simulated power matches the analytic power formula for the same sample size and effect (Tue).
- Geo precision loss matches the design effect, 1 + (m − 1) × ICC (Thu).
- A 30% spillover leak gives about 70% of the true effect at user level.
- Peeking inflates the false-positive rate above 5%.

### 2. Published marketplace cases (optional)

One qualitative slide citing published marketplace write-ups on interference and switchback designs, only if Saturday has room.

### 3. Agent benchmark (\~2 h)

Owner: stats lead writes the scenarios (Wed), eng lead builds the scorer (Thu).

- 15–20 plain-English scenarios, each with an expected spec and an expected recommendation; the 5 golden questions are a subset.
- Includes traps, such as a user asking for a user-level test under heavy spillover.
- Scores: field extraction accuracy, recommendation correctness, and cost and speed per model from the Fireworks routing log.

### 4. Baseline comparison (\~3 h)

Owner: eng lead runs it (Fri) on the benchmark scenarios. It answers "does this beat what people do today?"

| Arm | What it does |
| --- | --- |
| (a) Default practice | Power calculator plus a user-level test |
| (b) Plain LLM | Same model answers the question with no simulation |
| (c) Our system | Agent plus simulation |

- Scores: right design chosen, wrong-decision rate (the headline number), and error in recommended test duration.
- Avoiding circularity: expected answers are hand-labeled from textbook reasoning before any arm runs, and the set includes easy cases where default practice is correct.

## Stretch features (Thu–Sat)

The red team agent is the top stretch feature because it puts Nexus model routing at the center of the demo. Build the features in this order once one question runs end to end, and stop at Saturday's noon freeze.

| Priority | Feature | Stats lead (Mayarak) | Eng lead (husband) | Notes |
| --- | --- | --- | --- | --- |
| 1 | Red team agent | Validation gate and attack-damage scoring, \~3 h | Agent loop, parallel fast-model calls, retry on failed test, routing log UI, Ultra-fast vs. standard timing comparison, 5–6 h | Steps below |
| 2 | Run all failure modes by default | Ranking logic, 1 h | Report UI, 1 h | Report shows the top 2 risks first; the user can deprioritize the rest |
| 3 | Intake chat | Question wording and labeled defaults, 1 h | Form-filling loop and confirm card, 2 h | LLM fills a fixed spec (change, metric, unit, baseline, traffic, smallest lift worth detecting) and lists missing fields; plain code picks the next question until every field is filled or the user declines. Baseline: upload a sample CSV or answer 3 quick questions |
| 4 | Second demo scenario | B2B SaaS upgrades with account-level randomization (team seats), 2 h | — | Shows the agent choosing a different unit of randomization |
| 5 | CSV calibration (if time) | `calibrate(df)` returning the same param spec, 2–3 h | Upload and column check, 1 h | Columns: date, region\_id, user\_id, metric. Raw rows are discarded after summarizing |
|  | **Total** | **9–10 h** | **9–10 h** |  |

**Red team agent steps**

1. A strong model proposes 5–10 ways the chosen design could fail, for example delivery backlogs lasting longer than the switchback window.
2. Fast models write each attack as a simulation module, in parallel.
3. Each module runs through the validation gate automatically; a module that fails is sent back for a retry.
4. Valid attacks run against every design and are ranked by the damage they do.
5. *(Not built.)* Fast models re-tune design parameters, such as the switchback window or cluster size, until a design survives. The shipped app suggests a simulated surviving design instead (see `docs/red-team-spec.md`).

**Next steps slide (not built):** chat history, an experiments log of past tests, more hand-built failure modes such as novelty decay (the red team covers these attacks), and automatic predicted-vs-actual recalibration.

## Handoff routine

The last 10 minutes of every shift go to a written handoff, plus a 10-minute talk when shifts change.

1. Push all work; CI must be green, or say why in the note.
2. Add a new entry at the top of `HANDOFF.md` in the repo, using the template below.
3. Tell the other person in person: the one thing they should start with and any question blocking you.
4. The next person reads the note, runs the end-to-end check, then starts.

```markdown
## <date> · <Stats lead | Eng lead> · <hours worked>

**Done**
- 

**In progress** (branch, what is left)
- 

**Tests**: CI green? Golden question 1 OK? Anything skipped?

**Decisions made** (and why)
- 

**Questions for you / blocked on**
- 

**Start here next shift**
- 
```

## Milestones and pre-submit checklist

**Before Monday**

- [ ] Both registered, each with the email tied to a Nexus account
- [ ] Confirm on Discord that a two-person team is eligible
- [ ] Read the spec together and agree on the interface contract

**Milestones**

- [x] Mon: both MVP designs pass validation
- [x] Tue: one question runs end to end
- [x] Wed: MVP live at a public URL
- [x] Fri: 4 designs × 3 failure modes pass tests; red team runs end to end; benchmark and baseline results in
- [x] Sat noon: feature freeze (final wording/scoring fixes landed Sunday; see `HANDOFF.md`)

**Pre-submit (Sunday)**

- [ ] Deployed app works from a fresh browser with no login
- [ ] All golden questions pass in the deployed app
- [x] README covers setup, methods, and how Nexus routing is used
- [ ] Demo video is 2–3 minutes and shows the routing log
- [ ] Submitted on HackerSquad before Sunday night (deadline Dec 21, 1:59 AM Mexico City time)
