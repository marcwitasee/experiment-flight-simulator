# To-do: eng lead, Dec 17–20

About 5 h per day, ~2 h Sunday. Priority order within each day. Feature freeze Saturday noon.
Deadline Dec 21, 1:59 AM Mexico City time (07:59 UTC); aim to submit Sunday evening.
Context: stats lead's handoff in `HANDOFF.md`; prompt rules at the bottom of `docs/benchmark-scenarios.md`;
UI mockups in `docs/mockups/`.

## Thursday, Dec 17
1. **Merge the `stats-tuesday` PR.** OK the new `note` column in `run_simulation` results (show it when a cell is NaN). Fix the flaky app test by dropping SRM and novelty from the app grid.
2. **Streamlit resource warning:** `st.cache_data` on results; 200 runs per cell (500 as a "precise" option); max 2 parallel workers; precompute the demo scenarios. Fallback host: Hugging Face Spaces, only if still needed.
3. **Paste the prompt rules** from `docs/benchmark-scenarios.md`: Intake I1–I3, Plan P1–P5, Recommend R0–R12. Intake keeps `shared_resource` and `cluster_type` as agent-only notes (no contract change) and rates each risk for this user: none / low / medium / high.
4. **Plan step (agent step 2):** pick designs and which problems to sweep; only plausible ones (P5), for speed. Show a "routed to X" tag on each AI step so judges see Nexus choosing models.
5. **Benchmark scorer:** check spec fields, design AND main risk (S2 got the right design for the wrong reason).
6. **Quick fix:** color the current heatmap by distance from 0 (|bias|), not signed bias. Temporary until the redesign.
7. **Start the red team loop:** strong model proposes attacks; fast models write modules in parallel.

## Friday, Dec 18
1. **Accessible results page** (see mockups): recommendation card on top; break-even ✅/⚠️/❌ grid with plain labels and a "likely for you" line per column; guardrail cards for peeking and SRM with their fixes; everything technical under "Show the math". Wording: `docs/plain-language.md`.
2. **Red team:** retry on failed validation, routing log UI, Ultra-fast vs standard timing comparison.
3. **Baseline comparison runs** on the benchmark: (a) power calculator + user-level, (b) plain LLM, (c) our system. Headline = wrong-decision rate.
4. 11:00 AM showcase and submission walkthrough.

## Saturday, Dec 19 (freeze at noon)
1. UI polish, then **freeze at noon**.
2. Bug fixes, final deploy, fresh-browser check with no login.
3. Screen recordings for the demo video.

## Sunday, Dec 20 (~2 h)
- Edit the video; confirm all golden questions pass in the deployed app; **submit on HackerSquad**.

## If time (least important last)
1. Pre-registration download.
2. LLM judge scoring the 17 benchmark scenarios (another Nexus use).
3. Second-opinion reviewer: a second model checks each recommendation against R0–R12.
4. Plain-language report in English and Spanish.
5. LoRA fine-tune of the intake model (very late stretch only).
