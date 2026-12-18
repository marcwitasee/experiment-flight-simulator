# Demo video script — 2–3 minutes, five beats

Dec 18, 2026 · for Saturday's screen recordings and Sunday's edit.

Main story: **S1, delivery fee in a shared-driver marketplace** (golden case).
Optional second demo: **S5, B2B SaaS upgrades by company account**.
Every on-screen label below matches the current app (`app_ui.py`,
`results_view.py`, `recommend.py`, `redteam.py`); anything that depends on a
branch still landing before the freeze is flagged with **⏳ verify at record
time**.

Total runtime: **2:45** (2:05 for beats 1–4, 30–40 s for beat 5). Trim to 2:30
by cutting the "Show the math" sweep tour and one red-team line if needed.

---

## At a glance

| Beat | Time | Budget | Screen | Spoken point |
| --- | --- | --- | --- | --- |
| 1. Problem | 0:00–0:20 | 20 s | Title / a plain slide or the empty app | A bad test design wastes 4 weeks and gives the wrong answer |
| 2. Flawed design / ask the question | 0:20–0:50 | 30 s | Intake chat + confirm card | Ask in plain English; the agent fills the facts; the standard split looks fine |
| 3. Crash test | 0:50–1:35 | 45 s | Collapsed **Crash test** expander | Splitting customers 50/50 shows ~70% of the real effect; taking turns by city survives; guardrail cards |
| 4. Fix / recommendation | 1:35–2:05 | 30 s | **Our recommendation** card + second-opinion line | Take turns by city, 7-day blocks, full 28 days; skip day 1 of each turn; fix the end date |
| 5. Under the hood | 2:05–2:45 | 30–40 s | **Red team**, timing box, **Show the math** routing log, benchmark numbers | Nexus Auto routes each step; red team attacks the design; a second model checks the card; benchmark comparison |

---

## Before you record (setup)

1. **Deploy the final build and reboot the app.** Streamlit Cloud keeps old
   package modules after a push until you click **Manage app → Reboot app**
   (`docs/deployed-check-2026-12-17.md`, issue 1). Reboot after every push,
   then load the public URL in a fresh window with no login.
2. **Run S1 once as a warm-up** so the Plan/Recommend/review calls are warm and
   you know the timings. The simulation runs 200 pretend experiments per cell
   and takes roughly 2–3 minutes on Community Cloud (S1 was 185 s in the
   Dec 17 check: Plan ~47 s, Simulate + Sweep + Block sweep ~127 s, Recommend
   ~8 s). Budget a few extra seconds for the review call.
3. **Know what is landing before the freeze** and confirm each is on the
   deployed build:
   - Second-opinion review line under the recommendation card
     (`review_note_html`, shows `🔎 Second-opinion check: passed.` or
     `revised (…)`). ⏳ verify at record time — merge the reviewer branch first.
   - Plain-language report download (English / Spanish radio + download
     button). ⏳ verify at record time — merge the report branch first.
   - Red team fix suggestions for attacks that broke the design (a suggested
     surviving design, or "No simulated design held — treat as a remaining
     risk"). ⏳ verify at record time.
4. **Browser setup:** 100% zoom (or 110% if recording 1080p), light theme
   (checked readable on Cloud; dark mode untested), bookmarks bar hidden,
   cursor visible, notifications off. Use a clean window; do not show the
   Streamlit toolbar menus.
5. **Record in clips**, one per beat, so a slow model call or a typo only
   costs one clip. Speed up the simulation wait in editing (see "Editing
   notes").
6. **Fill the benchmark placeholders** from `docs/benchmark-comparison-*.md`
   (being produced separately) before narration. **Do not invent numbers.**

---

## Beat 1 — Problem (20 s)

**On screen:** Title card, or the empty app with the chat prompt
`Describe the experiment you want to run…` visible. No typing yet.

**Narration (about 45 words):**
> "Meet a food-delivery team. They want to test free delivery against a $2.99
> fee. They have 20 cities, 50,000 weekly customers and four weeks of traffic.
> The catch: customers in the same city share the same couriers — so a
> standard A/B test may not measure what they think it measures."

**Highlight:** the pitch in one line: *a flight simulator for experiments,
before you spend weeks of traffic.* If there is a title card, put the app name
and the one-line pitch on it.

---

## Beat 2 — Flawed design / ask the question (30 s)

**On screen:** the intake chat.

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
4. Cut (or time-lapse) the spinner: "Running simulations…", then "Writing
   recommendation…", then "Second-opinion check…". Caption the cut: e.g.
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

## Beat 3 — Crash test (45 s)

**On screen:** the results page, scrolled to the **Crash test** expander
(collapsed by default, labelled
`Crash test — ✅/⚠️/❌ grid for every design × what could go wrong`). Expand it.

1. Rest on the heading **How much can go wrong before each design breaks?** and
   the caption "For each problem, we turned it up step by step (200 pretend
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
> "This is the crash test. Each column is something that can go wrong, turned
> up step by step until a design breaks. Under 'If everything goes to plan',
> splitting people 50/50 looks great. But under 'People influence each other',
> it turns red: when customers share couriers, a customer-by-customer split
> shows only about 70% of the real effect — roughly a quarter low — and it
> breaks once just 10% of the lift leaks. Taking turns by city survives
> spillover. The amber cell tells us the catch: the fee change lingers, so
> turns need to be long enough — about seven days — and you skip day one of
> each turn. Checking results early and some customers never getting the
> change hurt every design the same way, so they get their own guardrail cards
> and fixes."

**Highlight:** the red cell in the **Split people** × **People influence each
other** square, and the fix line in the amber cell of **Take turns by region**.
**Numbers in this beat are placeholders to confirm against the recorded run**:
"about 70% / about 27% low" and "breaks once 10% leaks" come from the S1
answer key and the Dec 17 deployed run; read the live cell text while
recording and adjust the voice-over if the 200-run numbers differ slightly.

---

## Beat 4 — Fix / recommendation (30 s)

**On screen:** scroll back up to **Our recommendation**.

1. Rest on the green card: the title (e.g. **Take turns by city, switching
   every 7 days**), the small print `(switchback, 7-day turns)`, the "why"
   sentence with the key number in bold, the **Do:** bullets (fix the end date
   — day 28 — in advance and don't stop early; skip the first day after each
   switch), and **Check before trusting results:** the split of cities is close
   to 50/50.
2. Show the catch-rate sentence the app appends from the "If everything goes
   to plan" cell (e.g. "Catches a real effect of your size 88 times out of
   100.").
3. Rest briefly on the line under the card: `🔎 Second-opinion check: passed.`
   (or `revised (…)` if the reviewer changed the card). ⏳ verify at record time.
4. Mention that the recommendation repeats the plan's notes and the block
   sweep: 7 days is the shortest turn length that stays unbiased.

**Narration (about 65 words):**
> "Here is the fix, in plain English. Take turns by city, switching every seven
> days, over the full 28 days. Skip the first day after each switch so the
> lingering effect washes out. Fix the end date now and don't stop early.
> Check that the split of cities is close to 50/50 before trusting the results.
> And a second model checked this card against the same rules — it passed."

**Highlight:** the card title, the bold number in the "why" line, and the
second-opinion line. If the reviewer revised the card, say so: "the second
model caught a missing point and rewrote the card" — and show the revised
title.

---

## Beat 5 — Under the hood (30–40 s)

**On screen (four quick stops, in order):**

1. **Red team.** Scroll to **Red team: we tried to break this recommendation**
   and click **Run red team** (if not already run — run it before recording
   Beat 5 so you can cut the wait). Show:
   - the headline "N attacks invented · M passed our validity check · K broke
     the recommended design";
   - the attack table (what could go wrong → what it did to the recommended
     design → fix or note), including one greyed-out rejected attack with its
     plain reason ("rejected: didn't change the result") and, for a row that
     broke the design, the suggested surviving design (or "No simulated design
     held — treat as a remaining risk");
   - the purple side box **How the AI did this (Fireworks Nexus routing)**:
     "Invent attacks · strong model", "Write N simulations · fast models, in
     parallel", "Validity check + retry", "Run attacks against all designs",
     and a Total line with "(vs ~X s one model, one at a time)";
   - open **Technical details** for a second and point at the **Attack-writing
     time by served model** table and its caption "Observational only: Nexus
     Auto chooses the model per call, so this is what actually ran, not a
     controlled comparison."
2. **Second-opinion check (if not shown in Beat 4).** One line under the
   recommendation card: `🔎 Second-opinion check: passed.` / `revised (…)`.
3. **Show the math.** Open
   `Show the math — raw numbers, sweeps, simulation settings, full routing log`
   and scroll to **Routing log**: one row per step with **Step, Model,
   Seconds, Prompt tokens, Completion tokens, Total tokens, Status**, then the
   caption "N step(s) · X s · Y tokens". Point at the rows: `Parse`, `Plan`,
   `Simulate` / `Sweep` / `Block sweep` (local Python), `Recommend`, `Review`
   (Nexus Auto, showing which model was served), and `Red team: …` rows.
   Also show the **Failure intensity sweeps** heading and the **Switchback
   block length** table with "Recommended block length: 7 days" if time
   allows.
4. **Downloads.** Scroll to the bottom and point at
   `⬇ Download pre-registration — design, end date and analysis plan to share with your team`
   and, if the report branch is merged, the language radio
   **Report language / Idioma del informe** (English / Español) and
   `⬇ Download plain-language report — share the results with your team`.
5. **Benchmark numbers.** Cut to a simple slide or the README table. Fill
   every placeholder from `docs/benchmark-comparison-*.md`:
   - Right design chosen: `[BENCHMARK: our system __% vs default practice __% vs plain LLM __%]`
   - Wrong-decision rate (headline): `[BENCHMARK: our system __% vs default practice __% vs plain LLM __%]`
   - Test-duration error: `[BENCHMARK: our system __ days vs __]`
   - Cost/speed from the routing log: `[BENCHMARK: median seconds per question __ s; tokens __]`
   - Golden set (S1–S5): `[BENCHMARK: __/5 right design]`

**Narration (about 100 words):**
> "Under the hood, every agent step runs through Nexus Auto, and the routing
> log shows which model was actually served for each step, with seconds and
> tokens. Then the red team attacks our own recommendation: a strong model
> invents ways the switchback could fail, fast models write each attack as a
> small simulation, and only attacks that pass the automatic checks and change
> the results are scored. It even shows the attack-writing time by served
> model. Before the card ships, a second model checks it against the same
> rules. And on the benchmark of hand-labelled scenarios, our system chose the
> right design `[BENCHMARK: __%]` of the time, against `[BENCHMARK: __%]` for a
> power calculator plus a standard A/B test. Download the pre-registration and
> the plain-language report, and you can hand the plan to your team."

**Highlight:** the routing-log table (the pre-submit checklist requires the
video to show it), the red-team timing box, and the benchmark headline number.
Do not read model names aloud unless they are stable — point at the column
instead.

---

## Optional second demo — S5, B2B SaaS upgrades by account (30–40 s)

Use this as a bonus clip if time allows, or in place of the benchmark slide.

**On screen:** start a new experiment (**New experiment** button resets the
chat and results), then paste:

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
analyze at the company level. Read the live row title while recording (the
pluralizer may show "companys").

**⏳ Verify before recording:** this run was *not* re-checked after the geo
design landed. The Dec 17 deployed check (older build) showed **No runnable
design** for S5 ("A geo/cluster design also fits this setup; it isn't simulated
yet."). On the current build geo is a real design, but the Plan model must
choose it. Rehearse once; if it still shows "No runnable design", either
redeploy/reboot and retry, or drop this clip and keep the benchmark slide.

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
- [ ] Second-opinion line visible on S1 (`🔎 Second-opinion check: …`).
- [ ] Plain-language report download visible (English / Español radio) — or
      note it as not yet merged and skip it in Beat 5.
- [ ] Red-team fix suggestions visible in the attack table.
- [ ] Warm-up S1 run done; confirmed the live S1 numbers for Beat 3
      (70% / ~27% low / 10% leak) and the card wording.
- [ ] Benchmark placeholders filled from `docs/benchmark-comparison-*.md`.
- [ ] Clips recorded (one file each, 1080p, cursor visible, no browser chrome):
  - [ ] `01_problem` — 20 s title or empty app.
  - [ ] `02_intake` — prompt + follow-up + confirm card + click **Run
        simulation** (cut the spinner; include a short shot of the spinner
        with a "~3 min → 10 s" caption).
  - [ ] `03_crash_test` — expand the Crash test expander, hover the red
        "Split people" cell, the amber switchback cell, guardrail cards,
        legend.
  - [ ] `04_recommendation` — green card, bold number, Do bullets, Check
        line, second-opinion line.
  - [ ] `05a_red_team` — click **Run red team** (or pre-run), headline,
        table with one rejected attack, timing box, Technical details.
  - [ ] `05b_routing_log` — Show the math → Routing log table + totals
        caption; block-length table if time.
  - [ ] `05c_downloads` — pre-registration button, report language radio +
        report button.
  - [ ] `05d_benchmark` — slide/README table with the filled numbers.
  - [ ] `06_s5_optional` — S5 run (only if rehearsed and clean).
- [ ] Spoken narration recorded separately (clean audio), or read live from
      this script; check each beat fits its budget at ~140 words per minute.
- [ ] Editing notes:
  - Time-lapse the simulation wait; keep the "Running simulations…",
    "Writing recommendation…" and "Second-opinion check…" spinners visible.
  - Zoom/underline the one number per beat (70% in Beat 3, 7 days in Beat 4,
    routing-log model column in Beat 5).
  - Caption any placeholder or cut ("simulation sped up").
  - Add a lower-third with the deployed URL so judges can try it.

---

## Known gotchas (from the Dec 17 deployed check and the app code)

- **Stale deploy after a push:** always **Manage app → Reboot app** before
  recording; otherwise the page serves old modules (old intake fields, no
  review line, no report download).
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
  invent a benchmark number — use the placeholders until
  `docs/benchmark-comparison-*.md` is filled in.
