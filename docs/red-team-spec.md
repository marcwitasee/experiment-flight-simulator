# Red team agent: one-page spec

**Goal:** after Recommend picks a design, the AI tries to break it with failure modes *we didn't
hand-build*, specific to this user's experiment. Valid attacks are simulated against every design;
if one hurts the recommended design, the app says so and suggests a fix.
**Why it matters for the pitch:** it puts Nexus routing at the center (one strong model thinks,
many fast models write code in parallel) and it's visible in the demo (mockup:
`docs/mockups/final-product-red-team.png`).

## Flow
```
Recommendation + spec + crash-test results
      │
 1. PROPOSE (strong model, 1 call)
      → 5–10 attacks as JSON: name, plain-English story, mechanism, intensity knob + range
      │
 2. WRITE (fast models, 1 call per attack, in parallel)
      → each attack as a Python failure module (same plug-in shape as failures/*.py)
      │
 3. VALIDATE (stats code, no LLM)  ← stats lead
      → load module safely, run validate_failure; on failure send the error back, 1 retry
      │
 4. RUN + RANK (engine, no LLM)    ← stats lead's scoring
      → sweep each valid attack against every design, break-even verdict, rank by damage
      │
 5. RE-TUNE (fast model, optional)
      → if the recommended design breaks, try a parameter fix (longer turns, bigger clusters), re-run
      │
 Red team card: attacks · damage · ✅/⚠️/❌ · fix · Nexus timing
```

## Contract for an attack module (what the fast model must write)
Same as hand-built failures (`docs/interface-contract.md`):
- `INTENSITY_KEY = "<spec key>"`, the knob; at 0 the attack must do nothing.
- `apply(data, spec, rng) -> data`: changes `outcome` (and/or `treated`) in the synthetic data;
  keep every column; no I/O, no network, numpy/pandas only.
- Optional `GRAIN`, `looks(spec)` as in existing modules.
Give the model in the prompt: the contract, the data columns, and ONE existing module
(e.g. `failures/spillover.py`) as an example.

## Validation gate (stats lead builds; eng calls it)
`gate(module_source: str, design="user_level") -> {"ok": bool, "error": str | None}`
- Rejects: syntax/import errors, forbidden imports (os, subprocess, requests, open…), crashes,
  columns dropped, no effect at max intensity, any effect at intensity 0 (via `validate_failure`),
  runtime over a limit.
- `error` is short and fed back to the fast model for the one retry.

## Damage scoring (stats lead)
`score(module, spec, designs) -> rows`: per design, break-even verdict + bias/FPR at the proposed
intensity. Rank attacks by damage to the **recommended** design.

## UI (eng lead)
Red team card under the recommendation: "N invented · M passed validation · K changed the plan",
table of attacks (plain story, damage, verdict, fix), rejected ones greyed out, and a timing box per
step (strong model / parallel fast models / validation / simulation) vs. sequential estimate.

## Done when
- One end-to-end run on the delivery-fee example (S1) in under ~60 s.
- At least 3 attacks pass the gate; a deliberately broken module is rejected with a clear error.
- Routing log shows which model served each call.

## Split of work
- **Eng lead:** steps 1, 2, 5 (prompts, parallel calls, retries), UI, timing.
- **Stats lead:** step 3 gate (Fri), step 4 scoring (Fri).
- **Agree Thursday night:** the `gate()` and `score()` signatures above, so both sides build in parallel.
