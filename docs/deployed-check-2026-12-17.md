# Deployed check — 2026-12-17

Streamlit Community Cloud app (`marcwitasee/experiment-flight-simulator`, branch
`main`, `app.py`, Python 3.11), checked at `a43bebd` (= `789b1ff` code + HANDOFF
entry). Driven through the browser, 11:46–12:00 CST. The red team block is not
on `main` and was not expected.

## Summary

- **Up, after a reboot.** The app loaded without "Error running app" and without
  a missing-secret error, but it was **serving the old intake** until I rebooted it
  (details below). After the reboot, everything that was tested locally works on
  Cloud.
- **No OOM, no timeouts.** No `Killed`, `MemoryError`, `BrokenProcessPool` or
  traceback in the Cloud log across three runs.
- **S1 end to end: 185 s on Cloud**, of which 47 s was the Plan LLM call. The
  simulation itself (simulate + sweep + block sweep) took 127 s, against ~104 s
  locally.
- **S2: user_level only, 51 s.** **S5: "No runnable design" path** with the geo
  note. S3 not run (time).

## 1. Loads

| Check | Result |
|---|---|
| "Error running app" / OOM page | Not seen |
| Intake chat appears | Yes |
| Missing `FIREWORKS_API_KEY` error | Not seen; intake, Plan and Recommend calls all returned `ok` |
| Running the code on `main` | **No, until rebooted** (see Issue 1) |

## 2. S1 — delivery fee (golden)

Input: the S1 question from `docs/benchmark-scenarios.md`, then
"Couriers are shared within a city. And we could turn it on per customer if we wanted."

Intake: two turns, then the confirm card. The card showed: food delivery · orders ·
"orders per customer per week" · count · baseline 0.80 per week ("0.8 per week
means about 3.20 per unit over your 28-day test") · 3% · interference "Shared
couriers / inventory / capacity" · "Each user" · 50000 users / 20 groups / 2500
per group · "city" · 28 days. Matches the answer key.

Plan: designs user_level + switchback; failures spillover, srm, peeking,
carryover (each with a reason under "Why these simulations"). 10 cells,
2,000 simulated experiments, 200 runs per cell.

Recommendation (verbatim):

> Your preferred customer-by-customer split is not safe here: with shared
> couriers, if 30% of the lift leaks to control customers it underestimates the
> lift by about 27%, and it already breaks once 10% leaks. Instead, alternate
> whole cities in 7-day blocks over the full 28 days, with a washout day at the
> start of each block; even then the lingering effect of the fee change can make
> the result about 7.5% low, so treat that as a remaining risk. Fix the stopping
> day in advance or use a sequential test—at 7 checks a fake win appears about 1
> time in 6—and randomize only eligible customers, check the split before
> reading results, and fall back to analyzing everyone as assigned if delivery is
> uneven.

Right design (switchback, 7-day blocks), with spillover and carryover numbers
quoted. Matches the answer key.

Matrix ("How each design holds up"):

| | No problems | Customers affect each other | Checking results early | Effect lingers |
|---|---|---|---|---|
| Split customers 50/50 | green "Holds up" | red "Breaks at typical levels · ~27% low · breaks once 10% of the lift leaks" | red "Breaks even when the problem is mild · fake wins 15% of the time · breaks after 2 looks" | amber "Holds up at typical strength · one noisy failure at 75% of the effect lingers" |
| Alternate cities over time | green "Holds up" | amber "Holds up at typical strength · one noisy failure at 10% of the lift leaks" | red "… fake wins 18% of the time · breaks after 2 looks" | red "Breaks even when the problem is mild · ~35% low · breaks once 25% of the effect lingers" |

SRM bar (red, full width): "Affects every design: some customers may never
actually get the change (e.g. old app versions). The test would show a fake win —
about 161% too high here. …"

Light theme: colours and text readable. "See the math" opens: plan rationale,
plan notes, metrics, three sweep tables, block-length table (1/2/3/7 days →
bias −34.59 / −20.77 / −18.13 / −7.51; "Recommended block length: 7 days").

Routing log:

| Step | Model | Seconds | Tokens |
|---|---|---|---|
| Parse | deepseek-v4p1-flash-1214-ultrafast | 1.45 | 2,532 |
| Parse | deepseek-v4p1-flash-1214-ultrafast | 1.36 | 2,403 |
| Plan | deepseek-v4p1-flash-1214-ultrafast | **46.86** | 4,058 (2,884 completion) |
| Simulate | local Python | 30.72 | — |
| Sweep | local Python | 87.18 | — |
| Block sweep | local Python | 9.21 | — |
| Recommend | deepseek-v4p1-flash-1214-ultrafast | 7.94 | 6,741 |
| **Total** | | **184.72** | 15,734 |

Wall clock from clicking "Run simulation" to the recommendation: about 3.5 min.

## 3. S2 — newsletter subject line (golden, easy case)

Reply: "Each subscriber can get their own subject line. Subscribers don't affect
each other — nothing is shared." Card: "Nothing shared" · "Each user" · 40000 /
1 group / 14 days, plus the caption "The simulation engine currently models count
metrics; binary and amount metrics are recorded but results are approximate."

Plan: **user_level only** (as expected). Failures: srm, peeking.

Recommendation (opening): "Split subscribers 50/50 and show the new subject line
to one half for the full 14 days (two weekly sends). With everything working, it
spots a 5% lift about 8 times out of 10 … but the test is fragile to two things:
… about 93% off … Also fix the stop date in advance: even checking the dashboard
twice … inflates fake wins to about 1 in 10 …"

Matrix: one row, "Split customers 50/50": "No problems" green, "Checking results
early" red ("fake wins 10% of the time · breaks after 2 looks"). SRM bar: "about
93% too high here".

Routing log: Parse 1.76 s · Parse 1.43 s · **Plan 5.54 s (glm-5p3)** ·
Simulate 18.43 s · Sweep 20.24 s · Recommend 4.05 s (glm-5p3) · **total 51.45 s**.

## 4. S5 — B2B accounts (golden)

Reply: "It has to be turned on for a whole company account at a time." Card:
"Team or account seats" · "Each account or team" · 15000 / 1200 / 12 per group ·
"company" · 28 days.

Result page (verbatim):

> **No runnable design**
> A geo/cluster design also fits this setup; it isn't simulated yet.
> No runnable design for this setup.
> No numbers are shown because this setup has no design the simulator can run yet.

That's the expected path. No matrix, no Recommendation, no routing log.

## 5. Cloud vs local

| | Local (sweep-runtime profile) | Cloud |
|---|---|---|
| S1 Simulate (grid) | ~20 s | 30.7 s |
| S1 Sweep | ~78 s | 87.2 s |
| S1 Block sweep | ~6 s | 9.2 s |
| S1 simulation total | ~104 s | 127.1 s |
| S1 Plan (LLM) | not profiled | 46.9 s |

Cloud runs about 20–50% slower per step, which fits 2–3 workers instead of 8.
Memory held: no OOM across S1 → S2 → S5 in one session. The main extra cost on
Cloud is the Plan call, not memory.

## Issues

### 1. Pushes to `main` don't take effect until the app is rebooted (high)

The Cloud log showed "Pulling code changes from Github… Updated app!" at 17:38
and 17:45 UTC, but the page (even in a fresh tab) still showed the old intake:
`missing: … experiment_unit, n_units, n_clusters, units_per_cluster`. Streamlit's
hot update reruns `app.py`, but `app.py` is a thin launcher. The
`experiment_flight_sim` package modules stay imported in the server process, so
none of the real code reloads. After **Manage app → Reboot app**, the new facts
intake appeared at once.

**Workaround (no code):** reboot the app after every push, before testing or
demoing. **Possible fix (not coded):** have `app.py` reload the package on each
run, or record the git SHA in the page footer so a stale deploy is visible. A
footer SHA is the cheaper, safer option.

### 2. Plan step latency swings with the served model (medium)

Plan took 46.9 s on deepseek-v4p1-flash (2,884 completion tokens) in S1, against
5.5 s on glm-5p3 (425 tokens) in S2. With Nexus Auto we don't choose the model,
so a demo run can lose ~45 s to Plan. The output looks long for what Plan
returns. Capping `max_tokens` and asking for terse reasons would bound it.
Needs a look at what deepseek emitted.

### 3. "Your preferred customer-by-customer split" (medium, wording)

The S1 user never preferred user_level. `preferred_design` means "default when
feasible", but Recommend reads it as the user's preference. It should say
something like "A customer-by-customer split is not safe here", or rename the
field in the prompt context.

### 4. Easy case reads as alarming (medium, judgement)

S2 is the "don't over-engineer" case (R5, main risk: none), but the
recommendation calls the test "fragile to two things", and the SRM bar says
"about 93% off". Plan added srm and peeking to a plain newsletter test, so the
page leads with risks the user never raised. Either Plan should leave srm out
when nothing suggests delivery failures, or Recommend should frame srm/peeking
as standard guardrails rather than fragility.

### 5. S5 dead end (medium, demo)

"No runnable design" gives no advice at all. The answer key says "randomize
whole accounts; analyze at account level". The page also says a geo design
"*also* fits", though nothing else does, and shows no routing log (the
`st.stop()` comes before it), so you can't see whether Plan ran or fell back.
A short no-numbers recommendation would make this a usable demo beat.

### 6. SRM bar text is generic (low)

"some customers may never actually get the change (e.g. old app versions)" is
shown for an email newsletter (S2). Matrix row labels also say "customers" for
subscribers ("Split customers 50/50").

### 7. Progress is hard to see during the run (low, UX)

After "Run simulation", the page stays scrolled down on the greyed-out confirm
card. The "Running simulations…" spinner is at the top, off screen. For ~3
minutes it looks frozen. A `st.status` or progress text near the button would
help.

### 8. Small formatting (low)

- Block-length table shows 4 decimals (−20.7738) where the sweep tables show 2.
- "Remaining risks: Sample ratio mismatch, Peeking, Carryover" under the
  Recommendation uses jargon that the plain-language style avoids elsewhere.
- Plan notes in "See the math" say "geo and cuped are excluded because they are
  not listed as available" and use design IDs (fine inside "See the math", but
  the phrasing is awkward).

### Not issues

- The earlier Cloud log was ~960 KB of `switchback.py:97: RuntimeWarning: invalid
  value encountered in sqrt` from the old build. None appeared after the reboot.
- Theme: the matrix is readable in light mode on Cloud. Dark mode not checked.

## What I'd fix before the demo

1. **Reboot after each push** (process, today). Optionally show the git SHA in
   the footer (small).
2. **"Your preferred …" wording** in Recommend (one prompt line).
3. **Bound Plan latency**: `max_tokens` + "keep each reason to one sentence".
4. **S5 no-design page**: add one plain recommendation ("randomize whole
   companies; compare company averages") and show the routing log.

Items 2–4 are small. None of them has been coded; waiting for a go-ahead.
