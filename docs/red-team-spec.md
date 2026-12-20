# Red team agent: one-page spec

**Goal:** after Recommend picks a design, the AI tries to break it with failure modes *we didn't
hand-build*, specific to this user's experiment. Valid attacks are simulated against every design;
if one hurts the recommended design, the app says so and suggests a fix.
**Why it matters for the pitch:** it puts Nexus routing at the center (one strong model thinks,
many fast models write code in parallel) and it's visible in the demo (mockup:
`docs/mockups/final-product-red-team.png`).

## Flow (as built)

```
Recommendation + spec + crash-test results
      │
 1. PROPOSE (strong model, 1 call)
      → 5–10 attacks as JSON: slug, title, mechanism, intensity knob + default,
        plain-English brief and how_to_detect
      → ideas that duplicate an already-simulated failure mode are dropped
      │
 2. WRITE (fast models, 1 call per attack, in parallel, up to 3 at once)
      → each attack as a Python failure module (same plug-in shape as failures/*.py)
      │
 3. VALIDATE (plain code, no LLM)          ← stats code
      → AST gate + isolated subprocess runner + validation.validate_failure;
        the attack must also move a pass-rule metric at its default intensity.
        On failure the error/checks are sent back to the writer for a retry
        (up to 2 retries).
      │
 4. RUN + RANK (engine, no LLM)            ← stats-lead scoring
      → each valid attack runs against every real design, scored against that
        design's no-failure baseline with the noise-aware pass limits; ranked by
        damage to the recommended design (broke, then held, then couldn't score)
      │
 5. FIX SUGGESTION (plain code)
      → if the recommended design broke, suggest a simulated design that holds
        on its own row under the attack (no credit for a baseline that already
        fails) and has power >= 80% to detect the user's effect; otherwise
        "No design both holds up and has enough power to detect your effect".
        (Automatic parameter re-tuning is not built.)
      │
 Red team card: headline · attack table · fix or note · Nexus timing box · Technical details
```

If no model is available or the propose call fails, the report says
"Red team unavailable: <reason>" and holds no attacks. Built-in failure modes
are never dressed up as attacks.

## Contract for an attack module (what the fast model writes)

Same as hand-built failures (`docs/interface-contract.md`):
- `INTENSITY_KEY = "<spec key>"`, the knob; at 0 the attack must do nothing.
- `apply(data, spec, rng) -> data`: changes `outcome` (and/or `treated`) in the synthetic data;
  keep every column; no I/O, no network, numpy/pandas only.
- Optional `GRAIN`, `looks(spec)` as in existing modules.
Give the model in the prompt: the contract, the data columns, and ONE existing module
(e.g. `failures/spillover.py`) as an example.

## Validation gate and sandbox (`redteam_sandbox.py`, `validation.py`)

- **AST gate:** only imports of `numpy`, `pandas`, `math` and `scipy.stats`; no
  dunder names/attributes; no file, OS, network or dynamic-code builtins; no
  classes; capped source size (20k chars) and AST nodes (2k); exec with a
  reduced `__builtins__` and a guarded `__import__`.
- **Isolated runner:** the parent app process never executes model code. A
  spawned subprocess receives the source, applies the gate, runs
  `validation.validate_failure` and the attack-damage simulation for each real
  design, and returns plain dicts. The child runs in a fresh temp directory
  with API keys scrubbed from its environment, CPU time limited, a wall-clock
  timeout enforced by the parent (kills the child on timeout), and on POSIX
  (other than macOS) an address-space cap relative to already-mapped memory
  plus a headroom budget.
- **Move check:** after `validate_failure` passes, the attack must actually
  move a pass-rule metric (`bias_pct`, `false_positive_rate`, or
  `ci_coverage`) at its default intensity, or it is sent back for a retry like
  any other failure.
- **Rejected:** syntax/import errors, forbidden constructs, crashes, dropped
  columns, no effect at the default intensity, any effect at intensity 0, or
  runtime over the limit. The error is short and fed back to the fast model
  for the retry.

## Damage scoring (`redteam_score.py`)

`score_row` scores each (attack, design) against the same design's no-failure
baseline using `validation.pass_limits` (the same noise-aware rule as the
sweeps, read from the row's `n_runs`, `sd_estimate`, `true_effect`):

- **broke** — outside a limit by more than the baseline already was (where the
  baseline is already over a limit, the attack must add at least one more full
  limit of excess).
- **held** — otherwise; becomes **too noisy to tell** when the design's
  no-failure power is below `summary.POWER_FLOOR` (50%).
- **couldn't score** — an error note, missing/NaN metric, implausible
  |bias| > 300%, or a spread at floating-point zero (the attack wiped out the
  signal).

`damage` is the largest excess over the limits as a multiple of the limit,
relative to the baseline; it is used only for ranking (broke first, highest
damage first; then held; couldn't score last).

## UI (`app_ui.py`, `results_view.py`, `redteam.py`)

The **Red team: we tried to break this recommendation** section sits after
Show the math, with a content-width **Run red team** button. After running:

- Headline: "N attacks invented · M passed our validity check · K broke the
  recommended design" (plain-language wording from `redteam_headline`).
- Attack table: what could go wrong → what it did to the recommended design →
  fix or note, with rejected attacks greyed out and their plain reason, and a
  caption for ideas dropped as duplicates of an already-simulated failure.
- Purple timing box **How the AI did this (Fireworks Nexus routing)**:
  proposal model, parallel writers, validity check + retry, run against all
  designs, and a plain Total.
- **Technical details** expander: ranked attacks (result on the recommended
  design, verdict, reason, damage), raw results per attack × design, rejected
  attacks with error detail, and the **Attack-writing time by served model**
  table (observational only: Nexus Auto chooses the model per call).

Every model call is logged in `RoutingLog` with the served model, seconds and
tokens; the `Red team: …` rows appear in the routing log like the other steps.

## Done when

- One end-to-end run on the delivery-fee example (S1) works in the app.
- At least 3 attacks pass the gate; a deliberately broken module is rejected
  with a clear error.
- Routing log shows which model served each call.
