# Demo video script — 2–3 minutes, six beats

Dec 20, 2026 · final script for Sunday's edit.

Main story: **S1, delivery fee in a shared-driver marketplace** (golden case).
Optional second demo: **S5, B2B SaaS upgrades by company account**.
Every on-screen label below matches the final app (`app_ui.py`,
`results_view.py`, `recommend.py`, `redteam.py`). The product name shown in the
UI and docs is **Preflight Lab** (the repo and Streamlit app URL keep the
original `experiment-flight-simulator` name).

Total runtime: **2:45** (2:05 for beats 1–5, 40 s for beat 6). Trim to 2:30
by cutting the "Show the math" chart tour and one red-team line if needed.

---

## At a glance

| Beat | Time | Budget | Screen | Spoken point |
| --- | --- | --- | --- | --- |
| 1. Landing | 0:00–0:10 | 10 s | Landing page: gradient hero, crash-test grid illustration, "How it works" cards, **Start crash-testing your experiment** button | A flight simulator for experiments: describe the test, and it finds a design that survives what can go wrong |
| 2. Problem | 0:10–0:25 | 15 s | Title card or the landing page held still | A bad test design wastes 4 weeks and gives the wrong answer |
| 3. Flawed design / ask the question | 0:25–0:55 | 30 s | Intake chat below the hero + confirm card; 5-step bar | Ask in plain English; the agent fills the facts; the standard split looks fine |
| 4. Crash test | 0:55–1:35 | 40 s | **Crash test** header + collapsed grid expander | Splitting customers 50/50 shows ~70% of the real effect; taking turns by city survives; guardrail cards |
| 5. Fix / recommendation | 1:35–2:05 | 30 s | **Our recommendation** card + grey "Checked by a second model." line | Take turns by city, 7-day blocks, full 28 days; skip day 1 of each turn; fix the end date |
| 6. Under the hood | 2:05–2:45 | 40 s | **Show the math** (charts + routing log), **Red team**, **Downloads**, benchmark numbers | Nexus Auto routes each step; red team attacks the design; a second model checks the card; benchmark comparison |

---

## Before you record (setup)

1. **Deploy the final build and reboot the app.** Streamlit Cloud keeps old
   package modules after a push until you click **Manage app → Reboot app**
   (`docs/runs/deployed-check-2026-12-17.md`, issue 1). Reboot after every push,
   then load the public URL in a fresh window with no login. The first screen
   is the landing page (hero, crash-test grid illustration, four "How it works"
   cards, and the primary **Start crash-testing your experiment** button with
   "Free to try · takes about 2 minutes" underneath).
2. **Fallback for a slow or flaky live run:** the landing page has
   **pre-computed example** buttons (S1 delivery fee, S5 B2B SaaS upgrades).
   They open the full results page instantly from a saved real run in
   `examples/` (the page says "Pre-computed example — a full real run saved
   on …"); the routing log, crash test, recommendation, downloads and red
   team are the genuine stored results. If the live simulation is slow or a
   model call fails, record Beats 4–6 from the example page and keep the
   live intake for Beat 3. Regenerate the snapshots with
   `scripts/build_demo_examples.py`.
3. **Run S1 once as a warm-up** so the Plan/Recommend/review calls are warm and
   you know the timings. The simulation runs 200 pretend experiments per cell
   and takes roughly 2–3 minutes on Community Cloud (S1 was 185 s in the
   Dec 17 check: Plan ~47 s, Simulate + Sweep + Block sweep ~127 s, Recommend
   ~8 s). Budget a few extra seconds for the review call.
4. **Confirm the final features are on the deployed build:**
   - The grey line under the recommendation card: `🔎 Checked by a
     second model.` (`review_note_html`; nothing is shown if the
     review call failed). No revised/kept bookkeeping or reasoning;
     that detail stays in the routing log's `Review` row.
   - Plain-language report download (English / Spanish radio + download
     button).
   - Red team fix suggestions for attacks that broke the design (a suggested
     surviving design with at least 80% power, or "No design both holds up
     and has enough power to detect your effect").
5. **Browser setup:** 100% zoom (or 110% if recording 1080p), light theme
   (checked readable on Cloud; dark mode untested), bookmarks bar hidden,
   cursor visible, notifications off. Use a clean window; do not show the
   Streamlit toolbar menus.
6. **Record in clips**, one per beat, so a slow model call or a typo only
   costs one clip. Speed up the simulation wait in editing (see "Editing
   notes").
7. **Benchmark numbers are filled** from the final run
   (`docs/benchmarks/benchmark-comparison-2026-12-20-final.md`); re-check them
   only if the benchmark is rerun. **Do not invent numbers.**

---

## Beat 1 — Landing (10 s)

**On screen:** the landing page, before clicking anything:
- the gradient hero: kicker "✈️ Preflight Lab" and the headline
  **"Test your experiment plan before you run it."**, with the short
  explanation underneath;
- the crash-test grid illustration next to the hero text;
- the four **How it works** cards: **01 · Describe**, **02 · Simulate**,
  **03 · Recommend**, **04 · Red team**;
- the primary button **Start crash-testing your experiment** (content-width,
  not full-width) with the caption "Free to try · takes about 2 minutes";
- below it, the two **pre-computed example** buttons (Delivery fee · 20
  cities; B2B SaaS upgrades · 1,200 companies) — leave them visible for a
  second; they are the fallback if the live run is slow.

Do not click yet — the click is the first move of Beat 3.

**Narration (about 22 words):**
> "Describe your experiment in plain English — this flight simulator runs
> thousands of pretend experiments to find a design that survives what can go
> wrong."

**Highlight:** the hero headline and the "How it works" cards; the Start button
is the hand-off to the next beat.

---

## Beat 2 — Problem (15 s)

**On screen:** a title card with the app name and one-line pitch, or the
landing page held still. No typing yet.

**Narration (about 36 words):**
> "A food-delivery team wants to test free delivery against a $2.99 fee: 20
> cities, 50,000 weekly customers, four weeks of traffic. But customers in the
> same city share couriers — so a standard A/B test may mislead them."

**Highlight:** the pitch in one line: *a flight simulator for experiments,
before you spend weeks of traffic.*

---

## Beat 3 — Flawed design / ask the question (30 s)

**On screen:** the intake chat, opened below the landing hero.

0. Click **Start crash-testing your experiment**. The chat opens **below the
   hero** (the hero stays on screen; the page scrolls down to it). The 5-step
   progress bar — **Understand, Plan, Simulate, Recommend, Red team** — shows
   at the top of the intake with Understand active.
1. Paste the S1 question into `Describe the experiment you want to run…`:

   > We run food delivery in 20 cities with about 50,000 weekly customers. We
   > want to test lowering the delivery fee to see if people order more.
   > Customers order about 0.8 times a week. We'd be happy with a 3% lift. We
   > have 4 weeks.

2. Answer any follow-up the agent asks. The usual follow-up is about shared
   drivers and what can be assigned; the answer that worked in the Dec 17
   deployed run was:

   > Couriers are shared within a city. And we could turn it on per customer if
   > we wanted.

   If it asks how often results will be checked, say: "Only at the end." (If
   you want to show the peeking guardrail card, say "We'll check once a week.")
3. When the **Confirm the setup** card appears, let the camera rest on it for
   two seconds: business type, primary metric, baseline (with the caption
   "0.8 per week means about 3.20 per unit over your 28-day test"), smallest
   lift 3%, what is shared ("Shared couriers / inventory / capacity"), finest
   level "Each user", 50,000 users / 20 groups / 2,500 per group, "city",
   28 days. Then click **Run simulation**.
4. Cut (or time-lapse) the spinner: "Planning the simulations…", then
   "Running simulations…", then "Writing recommendation…", then
   "Second-opinion check…". While Plan / Simulate / Recommend / Red team run,
   the 5-step bar highlights the step running now (▶). Caption the cut: e.g.
   *"~3 min → 10 s"*.

**Narration (about 65 words):**
> "We just type the question in plain English. The agent interviews us for the
> facts — traffic, baseline, smallest lift, what customers share — and never
> asks us to pick a design or a failure strength. Everything it extracted is on
> this confirm card, editable before anything runs. Nothing here says the
> standard customer-by-customer split is a bad idea. So let's crash-test it."

**Highlight:** the confirm card — the facts are shown and editable, and the
agent asks about *shared couriers* on its own. Do not dwell on the follow-up
question text; keep the card on screen.

---

## Beat 4 — Crash test (40 s)

**On screen:** the results page. From top to bottom the page is **Our
recommendation** → **Crash test** → **Show the math** → **Red team: we tried
to break this recommendation** → **Downloads**, each section with its own
header and a divider between them. Scroll to the **Crash test** header and its
caption "How much can go wrong before each design breaks? Open the grid to see
every design against what could go wrong." Then open the collapsed expander
labelled `Show the ✅/⚠️/❌ grid for every design × what could go wrong`.

1. Rest on the subheading **How much can go wrong before each design breaks?**
   and the caption "For each problem, we turned it up step by step (200 pretend
   experiments per step) and found the point where the design stops giving a
   trustworthy answer."
2. Point at the grid columns: **If everything goes to plan**, **People
   influence each other** ("riders share drivers · likely HIGH for you"),
   **Effect lingers after switching**.
3. Row **Split people** (small print "standard A/B test"): green under "If
   everything goes to plan"; red under "People influence each other" — breaks
   once a small share of the lift leaks; the cell says it shows only about
   70% of the real effect at the default strength (about 27% low). Green under
   "Effect lingers after switching" — a customer-level split isn't affected by
   carryover.
4. Row **Take turns by city** (small print "switchback, turns of several
   days" in the grid; the card shows "7-day turns"): green under "People
   influence each other"; amber under "Effect lingers after switching" with
   the fix "switch every 7 days and skip day 1 of each turn". Row **Split whole
   cities** (small print "cluster test") is also there for comparison.
5. Scroll to the guardrail cards under the grid: **Checking results early —
   affects every design the same way** (if the user said they check weekly) and
   **Some people never get the change — affects every design the same way**
   (sample ratio mismatch). Both are full-width cards, not columns, because
   they hurt every design the same way.
6. Briefly show the legend **How to read each box** (Never breaks / Works;
   Breaks past a point; Breaks at the smallest amount).

**Narration (about 100 words):**
> "This is the crash test: each column is something that can go wrong, turned
> up until a design breaks. Splitting people 50/50 looks great if everything
> goes to plan. But under 'People influence each other', it turns red: a split
> by customer shows only about 70% of the real effect — roughly a quarter low —
> and breaks once 10% of the lift leaks. Taking turns by city survives
> spillover. The amber cell is the catch: the fee change lingers, so use 7-day
> turns and skip day one. Checking results early and some people never getting
> the change hurt every design equally — they get guardrail cards."

**Highlight:** the red cell in the **Split people** × **People influence each
other** square, and the fix line in the amber cell of **Take turns by city**.
**Numbers in this beat are placeholders to confirm against the recorded run**:
"about 70% / about 27% low" and "breaks once 10% leaks" come from the S1
answer key and the Dec 17 deployed run; read the live cell text while
recording and adjust the voice-over if the 200-run numbers differ slightly.

---

## Beat 5 — Fix / recommendation (30 s)

**On screen:** scroll back up to **Our recommendation** at the top of the
results page.

1. Rest on the green card: the title (e.g. **Take turns by city, switching
   every 7 days**), the small print `(switchback, 7-day turns)`, the "why"
   sentence with the key number in bold, the **Do:** bullets (fix the end date
   — day 28 — in advance and don't stop early; skip the first day after each
   switch), and **Check before trusting results:** the split of cities is close
   to 50/50.
2. Show the catch-rate sentence the app appends from the "If everything goes
   to plan" cell (e.g. "Catches a real effect of your size 88 times out of
   100.").
3. Rest briefly on the grey line under the card: `🔎 Checked by a second
   model.` (it never says whether the second model revised or kept the
   card; that detail is in the routing log's `Review` row.)
4. Mention that the recommendation repeats the plan's notes and the block
   sweep: 7 days is the shortest turn length that stays unbiased.

**Narration (about 65 words):**
> "Here is the fix, in plain English. Take turns by city, switching every seven
> days, over the full 28 days. Skip the first day after each switch so the
> lingering effect washes out. Fix the end date now and don't stop early.
> Check that the split of cities is close to 50/50 before trusting the results.
> And a second model checked this card before we saw it."

**Highlight:** the card title, the bold number in the "why" line, and the
grey "Checked by a second model." line. (The line never says whether the
reviewer revised or kept the card; that detail is in the routing log's
`Review` row.)

---

## Beat 6 — Under the hood (40 s)

**On screen (on-page stops in page order, then the benchmark slide):**

1. **Show the math.** Scroll to the **Show the math** header (it sits above
   Red team) and open the collapsed expander
   `Raw numbers, sweeps, simulation settings, full routing log`:
   - **Why these simulations** and **Settings** (Cells, Simulated experiments,
     True effect, Runs per cell, baseline caption, settings table) — a quick
     pass.
   - **Raw results at the default strengths**: open the **Metric** dropdown
     and show the grouped bar chart, then open the collapsed **Show table
     details** expander to show the table.
   - **Failure intensity sweeps**: show the **Show false-positive rate too**
     toggle and the line chart per failure mode (with the break-even captions
     above each chart); the tables sit in **Show table details**.
   - **Switchback block length**: show the chart with its **Recommended**
     marker (and the caption "Recommended block length: 7 days."); the table
     sits in **Show table details**.
   - **Routing log**: one row per step with **Step, Model, Seconds, Prompt
     tokens, Completion tokens, Total tokens, Status**, then the caption
     "N step(s) · X s · Y tokens". Point at the rows: `Parse`, `Plan`,
     `Simulate` / `Sweep` / `Block sweep` (local Python), `Recommend`, `Review`
     (Nexus Auto, showing which model was served), and `Red team: …` rows.
2. **Red team.** Scroll to **Red team: we tried to break this recommendation**
   and click the content-width **Run red team** button (if not already run —
   run it before recording Beat 6 so you can cut the wait; the 5-step bar's
   Red team step shows ▶ while it runs). Show:
   - the headline "N attacks invented · M passed our validity check · K broke
     the recommended design";
   - the attack table (what could go wrong → what it did to the recommended
     design → fix or note), including one greyed-out rejected attack with its
     plain reason ("rejected: didn't change the result") and, for a row that
     broke the design, the suggested surviving design (or "No design both
     holds up and has enough power to detect your effect");
   - the purple side box **How the AI did this (Fireworks Nexus routing)**:
     "Invent attacks · <served model>" (the model the routing log shows ran
     the proposal call, or "proposal model" when it wasn't reported), "Write N
     simulations · fast models, in parallel", "Validity check + retry", "Run
     attacks against all designs", and a plain Total line;
   - open **Technical details** for a second and point at the **Attack-writing
     time by served model** table and its caption "Observational only: Nexus
     Auto chooses the model per call, so this is what actually ran, not a
     controlled comparison."
3. **"Checked by a second model." line (if not shown in Beat 5).** Scroll back
   to the grey line under the recommendation card: `Checked by a second
   model.`
4. **Downloads.** Scroll to the bottom to the **Downloads** header and point
   at the content-width button
   `⬇ Download pre-registration — design, end date and analysis plan to share with your team`,
   then the **Plain-language report** label, the language radio
   **Report language / Idioma del informe** (English / Español) and
   `⬇ Download plain-language report — share the results with your team`.
5. **Benchmark numbers.** Cut to a simple slide or the README table
   (source: `docs/benchmarks/benchmark-comparison-2026-12-20-final.md`, 17 hand-labelled
   scenarios, `main` @ `24b8249`):
   - Right design chosen: our system **82%** (14/17) vs default practice
     (power calculator + standard A/B test) **53%** (9/17) vs plain LLM
     **65%** (11/17).
   - Wrong-decision rate (headline; wrong design OR main risk missed): our
     system **47%** (8/17) vs default practice **82%** (14/17) vs plain LLM
     **41%** (7/17).
   - Test duration: our app reports power and the smallest detectable lift,
     not a duration, so there is no duration-error number; its simulated
     power differs from the textbook calculator by 22 points on average
     (interference and clustering the calculator ignores).
   - Cost/speed from the routing log: median **80 s** per question end to end
     (about **26 s** of that is model time), median **41k tokens**.
   - Golden set (S1–S5): **5/5** right design.
   - Say it straight if asked: the plain LLM still names the main risk more
     often; our gap is risks the plan invents or misses, not designs.

**Narration (about 100 words):**
> "Under the hood, every agent step runs through Nexus Auto, and the routing
> log shows which model was actually served for each step, with seconds and
> tokens. Then the red team attacks our own recommendation: a strong model
> invents ways the switchback could fail, fast models write each attack as a
> small simulation, and only attacks that pass the automatic checks and change
> the results are scored. It even shows the attack-writing time by served
> model. Before the card ships, a second model checks it against the same
> rules. And on the benchmark of hand-labelled scenarios, our system chose the
> right design 82% of the time, against 53% for a
> power calculator plus a standard A/B test. Download the pre-registration and
> the plain-language report to hand the plan to your team."

**Highlight:** the routing-log table (the pre-submit checklist requires the
video to show it), the red-team timing box, and the benchmark headline number.
Do not read model names aloud unless they are stable — point at the column
instead.

---

## Optional second demo — S5, B2B SaaS upgrades by account (30–40 s)

Use this as a bonus clip if time allows, or in place of the benchmark slide.

**On screen:** click **New experiment** (it returns to the landing page),
click **Start crash-testing your experiment** to open a fresh chat below the
hero, then paste:

> We sell project-management software to 1,200 companies with about 15,000
> users in total. We want to test a new onboarding flow to increase weekly
> active usage. Users in the same company collaborate a lot. Users are active
> about 3 days a week. Looking for a 4% lift in 4 weeks.

Answer the follow-up if asked: the change has to be turned on for a whole
company account at a time; 1,200 companies, ~15,000 users, 28 days. Confirm the
card (team/account seats, each account, 15,000 / 1,200 / 12 per group,
"company", 28 days) and click **Run simulation**.

**What should appear:** the Plan step picks the geo/cluster design (row
labelled with the user's word for groups, small print "cluster test") because
teammates share accounts; the crash test shows splitting people 50/50 leaking
inside an account, and the recommendation says to split whole companies and
analyze at the company level. Read the live row title while recording.

**Rehearse once before recording:** geo is a real design on the final build
(the Dec 17 deployed check predates it and showed **No runnable design** for
S5), but the Plan model must still choose it. If it does not on your run,
retry once or drop this clip and keep the benchmark slide.

**Narration (about 55 words):**
> "Same flow, different business. A B2B team sells to 1,200 companies, and
> teammates share an account. If you split users inside a company, the arms
> leak into each other. The agent spots that and splits whole companies
> instead — and tells us to compare company averages, because that's what we
> randomized."

**Highlight:** the unit of randomization changed with the business facts; the
same crash-test logic drives it.

---

## What to record (Saturday checklist)

- [ ] Final build deployed, app **rebooted** after the last push, URL loaded
      logged-out in a fresh browser window.
- [ ] Landing page shows the hero, the crash-test grid illustration, the four
      "How it works" cards and **Start crash-testing your experiment** with
      "Free to try · takes about 2 minutes".
- [ ] Grey line under the recommendation card reads
      `🔎 Checked by a second model.` on S1.
- [ ] Plain-language report download visible (English / Español radio).
- [ ] Red-team fix suggestions visible in the attack table.
- [ ] Warm-up S1 run done; confirmed the live S1 numbers for Beat 4
      (70% / ~27% low / 10% leak) and the card wording.
- [x] Benchmark numbers filled from `docs/benchmarks/benchmark-comparison-2026-12-20-final.md`.
- [ ] Clips recorded (one file each, 1080p, cursor visible, no browser chrome):
  - [ ] `01_landing` — 10 s hero, How it works cards, Start button.
  - [ ] `02_problem` — 15 s title card or landing page held still.
  - [ ] `03_intake` — click **Start crash-testing your experiment** (chat opens
        below the hero), prompt + follow-up + confirm card + click **Run
        simulation** (cut the spinner; include a short shot of the spinner
        with a "~3 min → 10 s" caption and the step bar ▶).
  - [ ] `04_crash_test` — **Crash test** header + caption, expand
        `Show the ✅/⚠️/❌ grid for every design × what could go wrong`, hover
        the red "Split people" cell, the amber switchback cell, guardrail
        cards, legend.
  - [ ] `05_recommendation` — green card, bold number, Do bullets, Check
        line, grey "Checked by a second model." line.
  - [ ] `06a_show_the_math` — **Show the math** expander: Why these
        simulations / Settings, Raw results **Metric** dropdown + chart +
        **Show table details**, sweeps **Show false-positive rate too** toggle
        + line charts, block-length chart + **Recommended** marker, Routing
        log table + totals caption.
  - [ ] `06b_red_team` — **Run red team** (or pre-run), headline, table with
        one rejected attack, timing box, Technical details.
  - [ ] `06c_downloads` — **Downloads** header, pre-registration button,
        **Plain-language report** language radio + report button.
  - [ ] `06d_benchmark` — slide/README table with the filled numbers.
  - [ ] `07_s5_optional` — S5 run (only if rehearsed and clean).
- [ ] Spoken narration recorded separately (clean audio), or read live from
      this script; check each beat fits its budget at ~140 words per minute.
- [ ] Editing notes:
  - Time-lapse the simulation wait; keep the "Planning the simulations…",
    "Running simulations…", "Writing recommendation…" and "Second-opinion
    check…" spinners visible.
  - Zoom/underline the one number per beat (70% in Beat 4, 7 days in Beat 5,
    routing-log model column in Beat 6).
  - Caption any placeholder or cut ("simulation sped up").
  - Add a lower-third with the deployed URL so judges can try it.

---

## Known gotchas (from the Dec 17 deployed check and the app code)

- **Stale deploy after a push:** always **Manage app → Reboot app** before
  recording; otherwise the page serves old modules (old intake fields, no
  review line, no report download, old landing page or results order).
- **Plan latency swings:** the Plan step took 47 s on one served model and
  5.5 s on another; the wall clock for S1 can vary by ~45 s. Cut the wait in
  editing; don't re-record because of it.
- **S5 on an older deploy:** shows **No runnable design**; see the optional
  beat above.
- **Fallback captions:** if a model call fails, the page shows
  "Deterministic fallback — …" under the card/plan. That is honest, but not
  the footage we want: rerun the clip.
- **Plain language:** the recommendation card avoids jargon; keep the
  narration equally plain ("shows only about 70% of the real effect", not
  "27% bias"). Formal terms belong in parentheses, if at all.
- **Numbers to confirm on screen:** the S1 numbers in this script come from
  the S1 answer key and the Dec 17 deployed run; the live 200-run cells can
  differ by a point or two. Read the live cell text while recording and adjust
  the voice-over. Never read a number the screen does not show, and never
  invent a benchmark number — the numbers above come from
  `docs/benchmarks/benchmark-comparison-2026-12-20-final.md`.
