# Plain-language wording and verdict rules

Goal: anyone can read the results without stats training. Answer first, details last.
Stats lead owns the wording and the verdict rules; eng lead owns the layout.
This is the reference the app code follows (`labels.py`, `summary.py`,
`results_view.py`, `recommend.py`).

## 1. Page layout (top to bottom)

1. **Our recommendation** — one sentence with the design, one "why" sentence
   with a number, 2–3 "Do:" bullets, one "Check before trusting results" line,
   then the grey `🔎 Checked by a second model.` line.
2. **Crash test** — collapsed expander holding the ✅/⚠️/❌ break-even grid
   (design × what could go wrong), plain labels, guardrail cards under the
   grid, legend below.
3. **Show the math** (collapsed) — plan rationale and notes, settings, raw
   results chart/table, failure-intensity sweep charts/tables, switchback
   block-length chart/table, routing log.
4. **Red team: we tried to break this recommendation** — Run red team button,
   attacks in plain words, damage, verdict, fix or note, timing box,
   Technical details.
5. **Downloads** — pre-registration and plain-language report (English /
   Spanish).

## 2. Labels

| Code name | Show as | Small print under it |
|---|---|---|
| user_level | Split people | standard A/B test |
| switchback | Take turns by {group} | switchback, {N}-day turns (or "switchback, turns of several days") |
| geo | Split whole {groups} | cluster test |
| cuped | Split people + use past behavior | CUPED, fewer people needed |
| none | If everything goes to plan | |
| spillover | People influence each other | subtitle from the intake's risk rating, e.g. "riders share drivers · likely HIGH for you" |
| peeking | Stopping early when it looks good | "you look once a week" |
| carryover | Effect lingers after switching | "habits carry over" |
| srm | Some people never get the change | guardrail card, not a grid column |

The user's own word for their groups ("city" / "cities", "company" /
"companies") replaces "region" / "regions" wherever it is known.

## 3. Numbers in plain words

| Metric | Sentence template |
|---|---|
| bias_pct = b | b within ±5: "close to the real effect"; b < 0: "you'd see only about {100+b}% of the real effect" (≈ 2/3 at −33); b > 0: "you'd see about {100+b}% of the real effect (too optimistic)" |
| false_positive_rate = f | "{1 in round(1/f)} chance of a false win (should be 1 in 20)" |
| power = p | "catches a real effect of your size {round(100p)} times out of 100" |
| ci_coverage = c | "the error bars contain the real effect {round(100c)} times out of 100" (details only) |
| note (NaN cell) | ❌ "Can't run with your setup: {note in plain words}", e.g. "needs at least 2 regions" |

## 4. Break-even version (the crash-test grid)

Main crash-test question: "How much can go wrong before each design breaks?"
Cell = break-even from the sweep, not a result at an assumed strength:

- **"If everything goes to plan" column:** ✅ **Works** when the no-failure
  power is at least 50% ("catches a real effect of your size N times out of
  100"); ⚠️ **Too small to detect** below 50% (power floor `POWER_FLOOR = 0.5`,
  with a fix: add more people / use CUPED for people-level designs, add more
  groups or test a bigger change for group-randomized designs).
- **Swept columns ("People influence each other", "Effect lingers after
  switching"):** a design breaks at the lowest tested intensity from which
  every higher intensity also fails the noise-aware pass limits
  (`validation.pass_limits`: bias limit 5% widened by 3 Monte Carlo standard
  errors of the mean estimate; FPR upper limit `0.05 + 2·√(0.0475/n)`; coverage
  lower limit `0.95 − 2·√(0.0475/n)`). A single failing point with passes
  around it is treated as Monte Carlo noise, not a break.
  - ✅ **Never breaks** — passes at every tested amount (up to 50% leaking /
    75% lingering); an isolated noisy point is noted in the detail.
  - ⚠️ **Breaks past {point}** — passes at lower amounts, fails from {point}
    up (e.g. "Breaks past 20%", "Breaks with short turns").
  - ❌ **Breaks at the smallest amount** — fails already at the lowest tested
    amount ("even 5% leaking makes it misleading").
  - ⚠️ **Works with {N}-day turns** — carryover judged at the recommended block
    length for switchback.
  - ➖ **Doesn't apply** — the problem cannot affect that design (e.g. carryover
    for user-level, geo and CUPED).
  - ➖ **Likely low risk for you** — the plan left the failure mode out for
    this setup; it can still happen, so keep it in mind.
  - ❌ **Can't run with your setup** — the design cannot run with the spec (note
    carries the reason).
- Column subtitle = how likely this problem is for THIS user (from the
  intake's risk rating: none / low / medium / high), or what they told us
  ("you said: once a week").
- Breaking cells carry a **Fix:** line. Spillover fixes name only designs that
  were simulated for the scenario and are not blocked by the crash test.
- Peeking and SRM are guardrail cards under the grid (they hurt every design
  the same way); the SRM wording follows the intake's risk rating.
- The raw numbers at the default strengths (30% leak, 7 looks, 0.5 carryover)
  live in **Show the math**.

Mockups: `docs/mockups/crash-test-breakeven.png` (crash-test section) and
`docs/mockups/final-product-red-team.png` (full results page).

## 5. Legend text (under the grid)

- ✅ **Never breaks / Works** — holds up at every amount tested (or catches a
  real effect of your size in the everything-goes-to-plan column).
- ⚠️ **Breaks past a point** — works until the problem gets worse than the
  stated amount; the fix tells you how to keep it safe.
- ❌ **Breaks at the smallest amount** — already misleading at the lowest
  amount tested, or can't run with your setup. Don't use it.

## 6. Recommendation template (for the Recommend prompt)

✅ **{design label}** ({small print})
{Why, one sentence, with the key number from the crash test.} {Power sentence.}
- **Do:** {fix 1, e.g. fix the end date in advance}
- **Do:** {fix 2, if any}
- **Check before trusting results:** {guardrail tailored to the case: app → old app versions; email → spam filters; regions → 50/50 split}

Avoid: code names, "bias", "FPR", "coverage", "p-value" in the top section.
Rules R0–R13 are listed in `docs/benchmark-scenarios.md`. A second-opinion
reviewer checks the card against the same rules and may revise its wording
only; a revised card must pass the same validation and jargon check.
