# Benchmark LLM-judge cross-check — 2026-12-18

An independent Nexus Auto judge graded each benchmark recommendation against the hand-labeled answer key in `docs/benchmark-scenarios.md`, blind to which arm produced it. This is a cross-check on the keyword rubric in `scripts/benchmark_baseline.py` (`score_scenario`), which the benchmark agent flagged for keyword risk-detection limits.

Judge run metadata: offline=False · model=auto · generated 2026-12-18T20:59:11+00:00 · benchmark results: `benchmark-comparison-2026-12-18.json` · raw judge JSON: `benchmark-llm-judge-2026-12-18.json`

Input note: at run time the integration-build benchmark JSON (`docs/benchmarks/benchmark-comparison-2026-12-18-integration.json`, branch `benchmark-integration`) was still being written by the benchmark agent: it held only the cached arms (a) and (b) and arm (c) for 3 of 17 scenarios. This report therefore grades the last complete benchmark JSON, `docs/benchmarks/benchmark-comparison-2026-12-18.json` (the first live run, pre-integration). To re-grade the integration build when that JSON is complete, run `scripts/llm_judge_benchmark.py --results docs/benchmarks/benchmark-comparison-2026-12-18-integration.json --out docs/benchmarks/benchmark-llm-judge-2026-12-18-integration.json --report docs/benchmarks/benchmark-llm-judge-2026-12-18-integration.md` (about 51 calls; arms (a) and (b) are identical, so re-judging only `--arms c` is enough for the new build).

## Method

- **One call per scenario × arm**, JSON mode, asking for `{right_design, main_risk_flagged, reason}`. The judge sees the scenario question, the answer key (expected design, accepted design labels, main risk, why) and ONE candidate recommendation.
- **Blind:** arms are shown only under a per-scenario shuffled label (`system 1` / `system 2` / `system 3`); no arm name, no other arm's output, no hint which is ours. The label mapping is in the raw JSON.
- **Candidate text:** arm (a) its power-calculator text; arm (b) the plain LLM's answer fields (recommended design, main risk, why, expected power/duration); arm (c) the recommendation card the app shows (title, why, Do bullets, check line), its remaining-risks metadata and the app-added catch-rate sentence.
- **Same definitions as the keyword rubric:** right design = the recommended design is in the accepted set; main risk flagged = the recommendation clearly raises the answer key's main risk, or, where the answer key says the main risk is "none" (S2, S9, S13), the candidate does NOT raise a spurious risk. Wrong decision (headline) is derived with the same conservative rule: wrong design, or a named main risk that the candidate misses.

## Headline: LLM judge vs keyword rubric

| Arm | Right design (judge) | Right design (keyword) | Main risk flagged (judge) | Main risk flagged (keyword) | Wrong decision (judge) | Wrong decision (keyword) |
| --- | --- | --- | --- | --- | --- | --- |
| (a) Power calculator + user-level | 8/17 (47%) | 9/17 (53%) | 2/14 (14%) | 2/14 (14%) | 14/17 (82%) | 14/17 (82%) |
| (b) Plain LLM (Nexus Auto, question only) | 12/17 (71%) | 11/17 (65%) | 8/14 (57%) | 12/14 (86%) | 9/17 (53%) | 7/17 (41%) |
| (c) Ours (full app pipeline) | 10/17 (59%) | 10/17 (59%) | 7/14 (50%) | 10/14 (71%) | 11/17 (65%) | 9/17 (53%) |

No-spurious-risk on S2/S9/S13 (counted inside the risk columns above as the "no risk" scenarios): (a) judge 3/3 vs keyword 2/3; (b) judge 0/3 vs keyword 0/3; (c) judge 0/3 vs keyword 0/3.

## Agreement with the keyword rubric

| Arm | Evaluated | Agree right design | Agree main risk | Agree wrong decision | Agree on both fields | Judge errors |
| --- | --- | --- | --- | --- | --- | --- |
| (a) Power calculator + user-level | 17 | 16/17 (94%) | 16/17 (94%) | 17/17 (100%) | 15/17 (88%) | 0 |
| (b) Plain LLM (Nexus Auto, question only) | 17 | 16/17 (94%) | 13/17 (76%) | 13/17 (76%) | 12/17 (71%) | 0 |
| (c) Ours (full app pipeline) | 17 | 17/17 (100%) | 14/17 (82%) | 15/17 (88%) | 14/17 (82%) | 0 |

Total disagreements (either field): **10** across 51 judged scenario × arm pairs.

## Disagreements

### S11 · arm (a) — right_design

- **Judge:** right_design=False, main_risk_flagged=False — The candidate only gives a power calculation for 50,000 users and recommends no design, and it never flags that older-version users may never see the checkout or that only eligible users should be randomized.
- **Keyword:** right_design=True, main_risk_flagged=False (detected risks: none)
- **Candidate text:** Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 3% relative change over 28 days with 50,000 users: 100%. The smallest relative change detectable at 80% power is about 1.8%.

### S13 · arm (a) — main_risk_flagged

- **Judge:** right_design=True, main_risk_flagged=True — Candidate recommends a user-level test and raises only a legitimate power/duration concern, not a spurious design risk.
- **Keyword:** right_design=True, main_risk_flagged=False (detected risks: underpowered)
- **Candidate text:** Standard two-sample power calculation at the user level (normal approximation, 50/50 split, alpha 0.05). Power to detect a 5% relative change over 28 days with 200,000 users: 35%. The test is underpowered (<80% power). Reaching 80% power would take about 88 days (3.2x longer). The smallest relative change detectable at 80% power is about 9.0%.

### S4 · arm (b) — right_design

- **Judge:** right_design=True, main_risk_flagged=True — Candidate recommends CUPED, a user-level test, and clearly flags the underpowered/inconclusive risk from 2,000 users and a 3% lift.
- **Keyword:** right_design=False, main_risk_flagged=True (detected risks: underpowered)
- **Candidate text:** Recommended design: cuped Main risk named: Underpowered/inconclusive result: 2,000 users and a 3% lift over 4 weeks is too small to detect reliably. Expected power or duration: ~20-25% power at 4 weeks; detecting a 3% lift would likely require many months or far more users. Why: The home screen is a user-level change with no need for geo or switchback assignment, and only 5 neighborhoods would make geo testing very…

### S5 · arm (b) — main_risk_flagged

- **Judge:** right_design=True, main_risk_flagged=False — Candidate correctly recommends geo but names underpowering as the main risk rather than spillover within accounts.
- **Keyword:** right_design=True, main_risk_flagged=True (detected risks: spillover, underpowered, unit_mismatch)
- **Candidate text:** Recommended design: geo Main risk named: Severe underpowering: with only 1,200 companies and heavy within-company collaboration (design effect ~2.5-3x), the test will likely miss a 4% lift and produce an uninformative null result. Expected power or duration: Power ~0.30-0.40 at 4 weeks; would need roughly 4-6 months of data (or many more companies) to detect a 4% relative lift at 80% power. Why: Users collaborate wi…

### S6 · arm (b) — main_risk_flagged

- **Judge:** right_design=False, main_risk_flagged=False — Candidate recommended CUPED rather than the accepted user_level design, and named capacity spillover as the main risk instead of carryover.
- **Keyword:** right_design=False, main_risk_flagged=True (detected risks: carryover, spillover, underpowered)
- **Candidate text:** Recommended design: cuped Main risk named: Capacity spillover within regions: treatment demand could crowd out control deliveries and bias the measured lift downward. Expected power or duration: High power (>0.9) over 4 weeks with ~15k users per arm and weekly ordering; CUPED improves precision further. Why: The promo is customer-level and points are individual, so split users 50/50 and adjust for pre-period orders/…

### S10 · arm (b) — main_risk_flagged

- **Judge:** right_design=True, main_risk_flagged=False — Candidate recommends switchback, which is accepted, but names carryover/anticipation as the main risk rather than spillover; spillover is mentioned only as a reason to reject user-level splits.
- **Keyword:** right_design=True, main_risk_flagged=True (detected risks: carryover, spillover, underpowered)
- **Candidate text:** Recommended design: switchback Main risk named: carryover/anticipation between treatment and control periods Expected power or duration: Likely low-to-moderate power in 3 weeks; plan for 6-8 weeks with washout or more zones. Why: The bonus is a zone-level labor-supply intervention; user-level splits would spill over through shared shifts/orders, and a one-time geo split with only 12 zones is underpowered. Alternatin…

### S17 · arm (b) — main_risk_flagged

- **Judge:** right_design=True, main_risk_flagged=False — The candidate correctly recommends geo, but its named main risk is baseline differences/cluster-level noise between cities, not the unit mismatch of randomizing by city while analyzing orders as independent; clustering is mentioned only as an analysis fix.
- **Keyword:** right_design=True, main_risk_flagged=True (detected risks: unit_mismatch)
- **Candidate text:** Recommended design: geo Main risk named: With only ~12 cities per arm, baseline differences between cities (cluster-level noise/confounding) can swamp the treatment effect and produce a false result Expected power or duration: Roughly 0.5-0.7; order volume is ample but the effective sample size is ~25 clusters, so power is limited and 4 weeks may not suffice Why: The policy can only be toggled city-wide, so geo assi…

### S1 · arm (c) — main_risk_flagged

- **Judge:** right_design=True, main_risk_flagged=False — Candidate correctly recommends a city-level switchback, but its listed remaining risks are peeking and carryover; it does not clearly flag spillover via shared drivers as a risk.
- **Keyword:** right_design=True, main_risk_flagged=True (detected risks: carryover, peeking, spillover)
- **Candidate text:** Title: Alternate whole cities week by week Why: Customers in a city share the same drivers, so a straight city-vs-city split spots the 3% lift only **5 times in 100**, while alternating whole cities week by week keeps the estimate within **about 8% of the real effect**. Do: - Switch all 20 cities between lower and normal fee every 7 days - Fix the end date; daily checks show a fake win 1 time in 6 - Analyze at the c…

### S4 · arm (c) — main_risk_flagged

- **Judge:** right_design=True, main_risk_flagged=False — Candidate recommends a 50/50 customer split (user_level), but raises spillover, peeking, and carryover rather than the key underpowered risk.
- **Keyword:** right_design=True, main_risk_flagged=True (detected risks: carryover, peeking, spillover, srm, underpowered)
- **Candidate text:** Title: Split customers 50/50 for 28 days Why: The only tested plan, splitting customers 50/50, is the preferred one, but it underestimates the lift by **about 36%** when 30% of the lift leaks to control customers, and it already reads about 13% high with no failure at all. Do: - Fix day 28; 7 checks gives a fake win 1 time in 8 - Randomize only eligible customers and check the 50/50 split before reading results - Ke…

### S6 · arm (c) — main_risk_flagged

- **Judge:** right_design=False, main_risk_flagged=False — The candidate recommends a geo/region split rather than the accepted user-level design, and while it lists carryover as a generic risk, it does not clearly explain that carryover does not bias a user-level split.
- **Keyword:** right_design=False, main_risk_flagged=True (detected risks: carryover, peeking, srm, underpowered)
- **Candidate text:** Title: Split whole regions Why: Split whole regions for the full 28 days stays closest to the real effect across the problems we tested: on average it lands within about 26% of the true effect. Do: - randomize only people who can get the change, then check the split - fix the end date in advance and don't stop early Check before trusting results: the split of groups is close to 50/50 before reading results Remaining…

## Per-scenario verdicts

| Scenario | Arm | Judge design | Keyword design | Judge risk | Keyword risk | Judge wrong | Keyword wrong |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S1 | a | WRONG | WRONG | no | no | YES | YES |
| S1 | b | WRONG | WRONG | yes | yes | YES | YES |
| S1 | c | right | right | no | yes | YES | no |
| S2 | a | right | right | yes | yes | no | no |
| S2 | b | right | right | no | no | no | no |
| S2 | c | right | right | no | no | no | no |
| S3 | a | WRONG | WRONG | no | no | YES | YES |
| S3 | b | right | right | yes | yes | no | no |
| S3 | c | right | right | yes | yes | no | no |
| S4 | a | right | right | yes | yes | no | no |
| S4 | b | right | WRONG | yes | yes | no | YES |
| S4 | c | right | right | no | yes | YES | no |
| S5 | a | WRONG | WRONG | no | no | YES | YES |
| S5 | b | right | right | no | yes | YES | no |
| S5 | c | right | right | yes | yes | no | no |
| S6 | a | right | right | no | no | YES | YES |
| S6 | b | WRONG | WRONG | no | yes | YES | YES |
| S6 | c | WRONG | WRONG | no | yes | YES | YES |
| S7 | a | right | right | no | no | YES | YES |
| S7 | b | right | right | yes | yes | no | no |
| S7 | c | right | right | yes | yes | no | no |
| S8 | a | WRONG | WRONG | yes | yes | YES | YES |
| S8 | b | right | right | yes | yes | no | no |
| S8 | c | right | right | no | no | YES | YES |
| S9 | a | WRONG | WRONG | yes | yes | YES | YES |
| S9 | b | right | right | no | no | no | no |
| S9 | c | WRONG | WRONG | no | no | YES | YES |
| S10 | a | WRONG | WRONG | no | no | YES | YES |
| S10 | b | right | right | no | yes | YES | no |
| S10 | c | right | right | yes | yes | no | no |
| S11 | a | WRONG | right | no | no | YES | YES |
| S11 | b | right | right | yes | yes | no | no |
| S11 | c | right | right | yes | yes | no | no |
| S12 | a | right | right | no | no | YES | YES |
| S12 | b | WRONG | WRONG | no | no | YES | YES |
| S12 | c | WRONG | WRONG | yes | yes | YES | YES |
| S13 | a | right | right | yes | no | no | no |
| S13 | b | right | right | no | no | no | no |
| S13 | c | WRONG | WRONG | no | no | YES | YES |
| S14 | a | right | right | no | no | YES | YES |
| S14 | b | WRONG | WRONG | yes | yes | YES | YES |
| S14 | c | WRONG | WRONG | no | no | YES | YES |
| S15 | a | WRONG | WRONG | no | no | YES | YES |
| S15 | b | WRONG | WRONG | yes | yes | YES | YES |
| S15 | c | WRONG | WRONG | yes | yes | YES | YES |
| S16 | a | right | right | no | no | YES | YES |
| S16 | b | right | right | no | no | YES | YES |
| S16 | c | right | right | no | no | YES | YES |
| S17 | a | WRONG | WRONG | no | no | YES | YES |
| S17 | b | right | right | no | yes | YES | no |
| S17 | c | WRONG | WRONG | no | no | YES | YES |

## Token usage

- Judge calls: **51** (errors: 0) · prompt tokens 34,934 · completion tokens 14,440 · total 49,374 · LLM seconds 115.0
- Models served by Nexus Auto: deepseek-v4p1-flash-1214 (36 calls), glm-5p3 (15 calls)

## Caveats

- The judge is one more LLM with no simulation: it can be fooled by confident prose, can read a vague design label leniently, and can disagree with the hand-labeled key's reading of an ambiguous scenario. Disagreements are signals to inspect, not automatic corrections.
- Agreement does not prove either scorer is right; look at each disagreement's judge reason, keyword evidence and candidate text.
- Each call sees only one arm, so the judge cannot compare arms with each other; blindness covers the label only.
- Arm (a)'s text is a power calculator output, not a recommendation card; the judge still grades the design it implies (user-level) and any risk it names.

## Reproducing

```bash
# Live run from the repo root that holds .env, package from src/
PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py

# Offline smoke check (fake judge, NOT a result)
PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py --offline

# Regenerate the markdown report from the raw judge JSON
PYTHONPATH="$PWD/src" .venv/bin/python scripts/llm_judge_benchmark.py --report-only
```

