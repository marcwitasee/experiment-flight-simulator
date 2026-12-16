# Handoff log

Newest entry at the top. The last 10 minutes of every shift go to a written
handoff here, plus a 10-minute talk at shift change. Before writing: push all
work, and make sure CI is green (or say why it isn't).

The next person reads this note, runs the end-to-end check (golden question 1
in the deployed app), then starts.

---
## 2026-12-15 · Stats lead · ~4 h

**Done** (branch `stats-tuesday`)
- Speed-up: the engine now draws one Poisson total per unit (or per cluster × day for switchback) instead of one per unit-day — identical statistics, ~15× faster (~10 ms per simulated experiment at 50k users). Designs/failures declare `GRAIN` and `time_edges` so the engine picks the coarsest data it can. Switchback's regression is plain numpy (matches statsmodels HC1 exactly).
- Stub swapped: `run_simulation` runs the real engine for every cell that has plug-ins; other cells (geo, cuped) still return the stub's placeholder numbers. New helper `is_simulated(design, failure)` → True/False so the UI can mark placeholder cells.
- Failure plug-ins: `failures/spillover.py`, `srm.py`, `peeking.py`, `carryover.py`. At 50k users: spillover → user-level bias −29%, switchback unaffected; SRM → +160% bias, 100% false positives (both designs); peeking (7 checks) → 12–14% false positives; carryover → switchback bias −31% with 1-day blocks.
- `sweeps.py`: `sweep_block_days(spec)` tries 1, 2, 3, 7-day switchback blocks under carryover and recommends the shortest unbiased one (7 days at carryover 0.5). Sits on top of `run_simulation`, no contract change.
- `analytic.py` + test: simulated user-level power matches the textbook formula (e.g. 61% vs 64% at 20k users, 94% vs 96% at 50k; the formula ignores the slightly larger variance in treatment).

**Tests**: all passing locally (old 48 + failures + analytic). CI on `stats-tuesday`: check.

**Decisions made** (and why)
- SRM uses the worst case: the least active treated users disappear. Shows that a 5% loss can fake a win bigger than the real effect.
- Peeking default is 7 checks (`peek_daily: 7` in `intake.py`, was 28): daily checks made the default grid ~4× slower; users can still choose daily.
- SRM stays as a module but should leave the default grid: it shows 100% false positives for every design and says nothing about design choice. Show it as a "guardrails" note under the recommendation instead.
- Contract tests: determinism test ignores `runtime_s` (measured time varies) and uses small `n_runs` so CI stays fast.

**Answers to your 5 questions**
1. Switchback grain: days for the demo; 2-hour windows go on next steps.
2. Failure sweep: separate layer on top (like `sweeps.py`), no contract change. Break-even = first setting where bias > 5%, false positives > 7%, or coverage < 93%.
3. `calibrate(df)` returns only the spec; raw rows are discarded. Yes.
4. Demo 2: account = `cluster_id` → geo/cluster design.
5. UI: show carryover (now real), hide novelty (cut).

**Questions for you / blocked on**
- **Speed:** the default grid (2 designs × 4 failures × 500 runs) takes ~3 min; peeking cells ~50 s each. Can you run cells in parallel (process pool) and/or lower the default runs? Target is 30 s.
- Remove `srm` from `DEFAULT_FAILURES` and add the guardrails note (and maybe `carryover` instead)?
- Peeking input: a dropdown (weekly / twice a week / every other day / daily) would be clearer than "number of looks"; the intake could ask "How often will you check the results?"
- Mark placeholder cells with `is_simulated` until geo and CUPED exist (Thu–Fri).
- Daily challenge for Dec 15: did either of us post it?

**Start here next shift** (stats lead)
- Wednesday plan: audit numbers, write the 15–20 benchmark scenarios (5 golden).


## 2026-12-15 · Eng lead · contract sign-off

**Done**
- Merged `stats-engine` into `main` (fast-forward), pushed, deleted the branch.
- Approved the plug-in signatures, the `cluster_id` / `unit_id` rename, and the
  new spec keys `block_days` and `metric_type`. `docs/interface-contract.md`
  updated: signatures marked approved, both keys added to the spec keys list,
  rename noted.
- Agent step 4 (Recommend) built: `recommend.py` calls Nexus Auto as the
  `Recommend` step (logged in `RoutingLog`), validates the model's JSON, and
  falls back to a deterministic recommendation without a key. Wired into
  `app.py` with per-run caching; 9 offline tests. Verified live in the local
  app (Nexus served `deepseek-v4p1-flash-1214-ultrafast`, 2.1 s, 1500 tokens).
  Note: that is an ultra-fast model, while the spec asks for a stronger one —
  pinning a model for step 4 is still open.
- Agent step 1 (intake) closed out. Live chat smoke test in the local app:
  question → extraction → one follow-up question → confirm card → run →
  recommendation pushed back on the preferred `user_level` design; Parse calls
  logged in the routing log. Added tests that `to_simulation_spec` always
  returns every required contract spec key, including when all values are
  defaulted.

**In progress** (branch, what is left)
- Nothing mid-flight on `main`.

**Tests**: 48 passing locally on `main` (37 + 9 + 2 new); CI on `main`: check. Golden question 1: not run (nothing deployed; golden set due Wed). Intake chat and Recommend both verified live in the local app.

**Decisions made** (and why)
- Plug-in signatures approved as written in `docs/interface-contract.md`
  (design = `assign` + `estimate`; failure = `apply` + optional `looks`;
  validation = `validate_design` / `validate_failure`).
- Column rename approved: `region_id` → `cluster_id`, `user_id` → `unit_id`.
- Spec keys approved: `block_days` (optional, default 1) and `metric_type`
  (optional: `count` | `binary` | `amount`; MVP stays `count` only).
- FPR pass band updated to 3–7% across `docs/spec.md`, `docs/build-plan.md`,
  `README.md`, and `docs/interface-contract.md` to match `validation.py`.
- Accepted the stats lead's request not to swap the stub on Tuesday: she speeds
  up the engine and swaps the stub herself.

**Questions for you / blocked on**
- **Switchback time grain:** `docs/spec.md` says region × **2-hour** windows,
  but the implementation runs on **days** (`block_days=1` = 1-day blocks). Is
  day-level granularity OK for the demo, or do we need 2-hour windows?
- **Swept failure settings** (still open from yesterday): should the sweep
  extend `run_simulation` (contract change) or sit on top as a separate sweep
  orchestrator? And how is "break-even" defined — first knob where bias > 5% or
  FPR > 6%?
- **CSV calibration** (still open from yesterday): confirm `calibrate(df)`
  returns only the spec and the raw rows are discarded.
- **Demo 2** (still open from yesterday): "account" is the randomization unit —
  map it to the geo / cluster design?
- **Novelty and carryover** (still open from yesterday): keep them selectable
  in the UI or hide them?

**Start here next shift** (stats lead)
- Speed-up, then swap the stub, then Tuesday's failure modes — as in your note.

---

## 2026-12-14 · Stats lead · ~1.5 h (late shift)

**Done** (all on branch `stats-engine`, not merged)
- Plug-in signatures proposed in `docs/interface-contract.md` (design = `assign` + `estimate`; failure = `apply` + optional `looks`).
- `data.py`: synthetic data generator (orders per user per day, Poisson; users and clusters differ; weekly pattern).
- `designs/user_level.py` and `designs/switchback.py` (region × day cells, regression with region and day effects).
- `engine.py` (Monte Carlo core) and `validation.py` (`validate_design`, `validate_failure`).
- `tests/test_designs.py`: both designs pass validation (bias, coverage, false positives).

**In progress** (branch, what is left)
- Nothing mid-flight. Stub NOT swapped yet (see blocker below).

**Tests**: 37 passing locally (your 30 + 7 new). CI on `stats-engine`: check. Golden question 1: not run (nothing deployed).

**Decisions made** (and why)
- Data columns renamed by role: `region_id` → `cluster_id`, `user_id` → `unit_id`, so the SaaS team-seats scenario (accounts) fits the same code.
- False-positive pass band is 3–7%, not 4–6%: with 500 runs the noise alone is about ±1 point, so 4–6% would fail a correct design ~30% of the time.
- Every failure module must name its strength setting, e.g. `INTENSITY_KEY = "spillover_leak"`, so validation can switch it off and check it does nothing. The red team agent's prompt needs this rule.
- Switchback accepts an optional new spec key `block_days` (default 1). After carryover exists, the engine will try 1, 2, 3 and 7 days and recommend the shortest unbiased one.
- Later in the week: a `metric_type` spec key (count | binary | amount); MVP stays count only.

**Questions for you / blocked on**
- **Please don't swap the stub on Tuesday.** The engine is correct but too slow at 50k users (~2.5 min per cell, ~15 min for the default grid; the contract tests would take ~1 h). I'll speed it up first thing tomorrow and do the swap myself.
- OK with the plug-in signatures and the `cluster_id` / `unit_id` rename?
- OK with the new spec keys `block_days` and (later) `metric_type`?
- Can you review and merge `stats-engine` once CI is green?

**Start here next shift** (stats lead)
- Speed-up (sum Poisson draws per unit / per region-block), then swap the stub, then Tuesday's failure modes.

---

## 2026-12-15 · Eng lead · spec sync

**Done**
- New spec (Dec 13 version) synced to `docs/spec.md`; the new build plan was
  byte-identical to the existing one, so no change there. Root duplicates
  removed.
- README pitch and agent flow updated to the interference-first framing.

**In progress** (branch, what is left)
- Nothing code-side; assessing gaps the new spec introduces (see below).

**Tests**: unchanged — CI green, 30 passing. Nothing deployed yet.

**Decisions made** (and why)
- `docs/spec.md` is the canonical spec; root copies removed to prevent drift.

**Questions for you / blocked on**
- **Swept failure settings** are new and not built. Each knob should run over
  a range and the output become the break-even threshold where a design stops
  being right. Does that extend `run_simulation` (contract change) or sit on
  top as a sweep orchestrator? And how is "break-even" defined — first knob
  where bias > 5% or FPR > 6%?
- **CSV calibration** (`calibrate(df)` over date, region_id, user_id, metric)
  is now in scope. Confirm it returns only the spec and the raw rows are
  discarded.
- **Demo 2** needs an account randomization unit. Map "account" to the geo /
  cluster design?
- Novelty and carryover are now "next step (red team covers it)". Keep them
  selectable in the UI or hide them?

**Start here next shift**
- Review the new spec against `docs/spec.md`, answer the four questions, then
  propose the sweep interface before the engine work starts.

---

## 2026-12-14 · Eng lead · ~2.5 h

**Done**
- Public repo at github.com/marcwitasee/experiment-flight-simulator, `main`
  protected by CI: pytest + ruff on every push, both green.
- `pyproject.toml` (Python ≥3.11, NumPy/pandas/statsmodels/Streamlit/openai;
  dev extras pytest, pytest-cov, ruff). `src/` layout.
- `run_simulation` **stub** in the exact contract shape: deterministic fake
  rows, validated design/failure names, failure modes move in the expected
  direction. The real engine replaces only the body.
- Streamlit skeleton: sidebar form, designs × failures heatmap with a
  bias / false-positive toggle, results table, recommendation, routing log.
  Dashboard now renders only after an explicit run.
- `RoutingLog` wrapper: times each step, captures prompt/completion/total
  tokens from either naming convention, logs failures and re-raises.
- Nexus Auto client (`nexus.py`): OpenAI-compatible endpoint, model `"auto"`,
  key from `FIREWORKS_API_KEY` or gitignored `.env`. Records the **served**
  model per call — the kickoff open question is resolved.
- LLM intake chat (Parse step): fixed JSON schema, plain-code validation,
  missing-field tracking, ≤4 template questions, confirm card with editable
  defaults; manual sidebar fallback when no key. Live-tested against Nexus:
  Parse routed to `deepseek-v4p1-flash-1017-ultrafast` in 1.8 s, 627 tokens,
  extracted every field correctly except the one it then asked about.
- Docs: spec, build plan, interface contract, ADRs 0001–0002.

**In progress** (branch, what is left)
- Nothing mid-flight. Next candidates: Recommend step (LLM writes the
  recommendation from the results table), Plan step (LLM picks designs and
  failure modes), deployment prep.

**Tests**: CI green on `main`. 30 passing locally: 6 contract, 6 routing,
18 intake/nexus (all offline, fake client). Golden question 1 end-to-end in a
deployed app: **not run yet — nothing is deployed**.

**Decisions made** (and why)
- Interface contract unchanged; stub swaps out behind it.
- LLM extracts into a fixed schema; plain code validates and picks questions
  (build plan's rule — the model never invents schema or estimators).
- Nexus Auto called through the OpenAI SDK; `response.model` feeds the
  routing log. See `docs/decisions/0002-nexus-auto.md`.
- Manual sidebar stays as the offline fallback, so demos and CI never depend
  on a live API.
- Deployment key model (hosted key vs user-provided) **deferred** — revisit
  before deploy. Note: deployed Streamlit apps read `st.secrets`, which
  `find_api_key()` does not check yet; it reads env and `.env` only.

**Questions for you / blocked on**
- Agree with the intake fields and defaults (baseline 0.8, effect 3%,
  traffic 50k, duration 28)? They came from the spec, but you own them.
- The contract says every design and failure mode is a plug-in with a fixed
  signature, but those per-module signatures aren't written down yet. Can you
  propose them before building the real engine?
- The stub's fake magnitudes (70% of effect surviving spillover, peeking FPR
  ~0.19) are placeholders — replace with whatever the real engine produces.
- Recommend step or Plan step next? My vote is Recommend (Tuesday's plan).

**Start here next shift**
- Read `docs/interface-contract.md`, then propose the plug-in signatures for
  designs and failure modes so the engine can slot in behind the contract.
- Replace the stub body with the real engine and run `pytest` — the contract
  tests should stay green without edits.

---

## Template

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
