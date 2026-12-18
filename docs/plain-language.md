# Plain-language wording and verdict rules (draft for review)

Goal: anyone can read the results without stats training. Answer first, details last.
Stats lead owns the wording and the verdict rules; eng lead owns the layout.

## 1. Page layout (top to bottom)
1. **Our recommendation** — one sentence with the design, one "why" sentence with a number,
   2–3 "Do:" bullets, one "Check before trusting results" line.
2. **Crash test** — ✅/⚠️/❌ grid (design × what could go wrong), plain labels, legend below.
3. **Red team** (when built) — attacks in plain words, damage, verdict.
4. **Show the math** (collapsed) — raw results table, sweeps, settings, routing log.

## 2. Labels
| Code name | Show as | Small print under it |
|---|---|---|
| user_level | Split people | standard A/B test |
| switchback | Take turns by region | switchback, N-day turns |
| geo | Split whole regions | cluster test |
| cuped | Split people + use past behavior | CUPED, fewer people needed |
| none | Nothing goes wrong | |
| spillover | People influence each other | case-specific, e.g. "riders compete for the same drivers" |
| peeking | Stopping early when it looks good | "you look once a week" |
| carryover | Effect lingers after switching | "habits carry over" |
| srm | Some people never get the change | guardrail note, not in the grid |

## 3. Numbers in plain words
| Metric | Sentence template |
|---|---|
| bias_pct = b | b within ±5: "close to the real effect"; b < 0: "you'd see only about {100+b}% of the real effect" (≈ 2/3 at −33); b > 0: "you'd see about {100+b}% of the real effect (too optimistic)" |
| false_positive_rate = f | "{1 in round(1/f)} chance of a false win (should be 1 in 20)" |
| power = p | "catches a real effect of your size {round(100p)} times out of 100" |
| ci_coverage = c | "the error bars contain the real effect {round(100c)} times out of 100" (details only) |
| note (NaN cell) | ❌ "Can't run with your setup: {note in plain words}", e.g. "needs at least 2 regions" |

## 4. Verdict per cell
Limits depend on the number of runs n (Monte Carlo noise, ±2 standard errors):
- FPR upper ok = 0.05 + 2·√(0.0475/n)  (≈ 7% at 500 runs, ≈ 8% at 200)
- coverage lower ok = 0.95 − 2·√(0.0475/n)  (≈ 93% at 500, ≈ 92% at 200)

| Verdict | Rule |
|---|---|
| ✅ Trustworthy | \|bias\| ≤ 5% AND FPR ≤ FPR-ok AND coverage ≥ coverage-ok |
| ⚠️ Use with care | not ✅, and \|bias\| ≤ 15% AND FPR ≤ 0.15 AND coverage ≥ 0.85 |
| ❌ Misleading | anything worse, or the cell can't run (note is set) |

Cell text = verdict word + the ONE number that caused it (bias → "shows ~X% of the real effect";
FPR → "1 in N chance of a false win"; ✅ under "Nothing goes wrong" → power sentence).
Power is shown on the recommendation and the "Nothing goes wrong" column, not as a verdict driver.
Open question: should power < 50% under "Nothing goes wrong" make the cell ⚠️ ("too small to detect")?

## 5. Legend text (under the grid)
- ✅ **Trustworthy** — lands close to the truth, false wins near 1 in 20, error bars hold the true value ~95 in 100 times.
- ⚠️ **Use with care** — off by a little (5–15%) or false wins up to ~1 in 7. Usable with the fix we suggest.
- ❌ **Misleading** — off by more than 15%, false wins above 1 in 7, or can't run with your setup. Don't use it.

## 6. Recommendation template (for the Recommend prompt)
✅ **{design label}** ({small print})
{Why, one sentence, with the key number from the crash test.} {Power sentence.}
- **Do:** {fix 1, e.g. fix the end date in advance}
- **Do:** {fix 2, if any}
- **Check before trusting results:** {guardrail tailored to the case: app → old app versions; email → spam filters; regions → 50/50 split}
Avoid: code names, "bias", "FPR", "coverage", "p-value" in the top section.

## 7. Break-even version (preferred main view, 12-16)
Main crash-test question: "How much can go wrong before each design breaks?"
Cell = break-even from the sweep, not a result at an assumed strength:
- ✅ "Never breaks" (trustworthy at every tested strength) / "Works" (Nothing-goes-wrong column, + power sentence)
- ⚠️ "Breaks past {point}" + the fix (e.g. "breaks if you look more than once → fix the end date")
- ❌ "Breaks at the smallest amount" (fails already at the lowest tested strength) or "Can't run with your setup"
Column subtitle = how likely this problem is for THIS user (from Intake I3: none / low / medium / high), or what they told us ("you said: once a week").
The one-strength grid (30% leak, 7 looks, 0.5 carryover) moves to "Show the math".
Mockup: /mnt/project-files/mockups/crash-test-breakeven.png
