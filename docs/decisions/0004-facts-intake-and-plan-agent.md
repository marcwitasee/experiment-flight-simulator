# 0004: Facts-only intake and LLM Plan agent

- **Date:** 2026-12-17
- **Status:** accepted (supersedes the intake schema and "all failure modes run"
  parts of [0003](0003-model-led-intake.md))

## Context

Live tests of 0003's intake showed three problems:

- **Intake asked the user to choose the design.** `experiment_unit` is the
  answer the simulator exists to give: when a user asked what to do, the model
  recommended customer-level randomization, the design the simulation flags as
  biased under shared-courier spillover. A declined unit silently defaulted to
  `user`.
- **The schema could not represent the facts that decide the design.** Store
  traffic had no field (so 12 stores became 12 people), friend-network
  spillover had no place, and `n_units` / `n_clusters` / `units_per_cluster`
  could contradict each other.
- **Every run evaluated every failure mode at fixed intensities.** The Plan
  step the spec promised (choose designs and failures from the question) was
  a fixed mapping, and block length was fixed at 1 day instead of being tested.

## Decision

- **Intake collects business facts, not a design choice.** Fields:
  `interference` (none / shared_supply / social_ties / shared_account /
  shared_location), `target_level` (user / account / location / everyone),
  `n_users`, `n_groups`, `group_label`, `group_size`, plus the metric, baseline
  and period, smallest lift and duration. `experiment_unit` and the
  `n_units` / `n_clusters` / `units_per_cluster` triple are removed.
  `n_groups` and `group_label` are required only when interference is not
  `none` or the target is not `user`. `n_users` counts people who can be
  assigned to an arm, never events, and the model never derives a count.
- **The intake model never recommends, ranks or promises designs.** When asked
  what to do it says the simulation compares designs. A declined `interference`
  is treated as unknown (conservative), never as `none`.
- **An LLM Plan step (`plan.py`) chooses designs and failure modes.** It gets
  the facts and the fixed library, reasons beyond explicit mentions ("absence
  of a mention is not absence of a risk"), and returns designs, failures
  (including `none`, and `srm` when some treated users cannot get the change)
  with a reason for each included and left-out failure. Plain code validates
  impossibility only: unknown names reject the plan; `user_level` only when
  `target_level == "user"`; switchback needs at least 2 groups; `geo`/`cuped`
  only when `is_simulated`; `none` is always kept. `preferred_design` is set by
  code (`user_level` when feasible). On a model or validation failure the
  deterministic facts-to-design rules (`intake.plan_designs`) and
  `GRID_FAILURES` are the fallback, with the reason shown.
- **Intensities are swept, never asked or chosen.** Every planned failure mode
  with a range is swept over its fixed `FAILURE_SWEEPS` range; sweep points at
  the default intensity reuse the grid row.
- **Block length is tested, not chosen.** When switchback is planned, the
  block-length sweep runs at 1, 2, 3 and 7-day blocks and the shortest unbiased
  length (or a washout note) is recommended. Plan sets no spec settings.
- **`geo` and `cuped` are gated** on `is_simulated` until their real plug-ins
  land; the plan notes that a geo/cluster design also fits when it is gated.
- **Recommend writes in plain language** following the step rules in
  `docs/benchmark-scenarios.md` (R0, R3, R4, R7, R8, R10, R11, R12) and gets
  the plan rationale, sweep summary and block-length sweep.

## Consequences

- `run_simulation` is unchanged; the Plan, sweeps and block sweep are layers
  above it. The Plan step adds one logged Nexus call per confirmed intake and
  is cached with its routing-log row.
- Tests stay offline: fake clients cover the Plan (valid plan, repairs,
  unknown names, fallback) and intake (fields, conditional requirements,
  count conflicts, declined interference).
- The intake is shorter and the design argument moves from the chat to the
  simulation results. The interview still asks nothing about intensities;
  `peek_daily`, `split`, `spillover_leak`, `carryover` and `srm_loss` remain
  labelled engine defaults. The per-transaction baseline period is an open
  item.
- `geo`/`cuped` remain placeholders until built; the red team agent is still in
  progress.
