# Interface contract

Agree on this signature Monday morning; then each side builds against it
without waiting for the other. The eng lead ships a stub returning fake rows in
this exact shape on Day 1; the stats lead's real engine replaces it on Day 2.

> Canonical source: `docs/build-plan.md`. If this file and the build plan
> disagree, the build plan wins and this file gets fixed.

## Simulation entry point

```python
def run_simulation(spec: dict, designs: list[str], failures: list[str],
                   n_runs: int = 500, seed: int = 42) -> pd.DataFrame:
    """One row per (design, failure) cell."""
```

### `spec` keys

`n_users`, `n_regions`, `days`, `baseline`, `true_effect`, `split`,
`spillover_leak`, `srm_loss`, `peek_daily`, `novelty_mult`,
`novelty_half_life`, `carryover`, `block_days`, `metric_type`, `pre_days`

- `block_days` — switchback block length in days (optional, default 1).
- `pre_days` — CUPED pre-period length in days (optional, default = test
  length `days`). The pre-period covariate is drawn per unit before treatment
  from the unit's own heterogeneity, so treatment and failures cannot affect it.
- `metric_type` — `count` | `binary` | `amount` (optional; MVP is `count` only).
- `baseline` is per unit per day (intake converts the user's stated period via
  `to_daily`; see `HANDOFF.md`).
- `peek_daily` — number of looks for the peeking failure; engine default 7.
  Not asked in intake: failure intensities are swept (see below).

### Real vs placeholder cells

`user_level`, `switchback`, `geo`, and `cuped` run the real engine for `none`,
`spillover`, `srm`, `peeking`, and `carryover`. `novelty` (a cut failure mode,
not in `PLAN_FAILURES` or `GRID_FAILURES`) still returns the stub's placeholder
numbers. `is_simulated(design, failure)` in `simulation.py` reports which is
which.

The app runs the failure modes the Plan step chose. `PLAN_FAILURES` in
`plan.py` = `none`, `spillover`, `srm`, `peeking`, `carryover`; `GRID_FAILURES`
in `simulation.py` = `none`, `spillover`, `peeking`, `carryover` remains the
deterministic fallback set. `srm` may be planned when some treated users
cannot get the change: it then runs as a grid row, and the results page shows
it as a red guardrail card under the crash test rather than a crash-test
column (the SRM guardrail card is shown either way, with wording that follows
the intake's risk rating). `novelty` is cut. `run_simulation` still accepts
every name in `FAILURES`.

### `designs` values

`user_level` | `switchback` | `geo` | `cuped`

### `failures` values

`none` | `spillover` | `srm` | `peeking` | `novelty` | `carryover`

### Returned columns

`design`, `failure`, `n_runs`, `true_effect`, `mean_estimate`, `bias_pct`,
`false_positive_rate`, `power`, `ci_coverage`, `sd_estimate`, `runtime_s`, `note`

- `sd_estimate` — optional column, **added 2026-12-17, pending eng lead's OK**:
  standard deviation of the per-run effect estimates (finite values only,
  ddof=1). The Monte Carlo noise behind `bias_pct`; NaN for placeholder cells
  and for cells that could not run. The sweep rows and the plain-language
  verdicts use it to widen the bias limit
  (`validation.pass_limits(n_runs, sd_estimate, true_effect)` — 5% plus 3
  Monte Carlo standard errors of the mean estimate), so a low-power design's
  noisy bias is not flagged as a break. See `HANDOFF.md`.
- `note` — empty string for normal cells. When a design refuses an impossible
  spec (e.g. switchback with fewer than 2 time blocks), the cell's metrics are
  NaN and `note` carries the reason for the UI. Added 2026-12-16; see
  `HANDOFF.md`.

## Sweeps and block-length sweep (layers above the contract)

The `run_simulation` contract itself is unchanged (same signature, spec keys,
and returned columns). Two layers sit on top of it:

- **Failure-intensity sweeps (`sweeps.sweep_cells`).** One row per design ×
  failure × intensity from `FAILURE_SWEEPS` (spillover 0.05–0.5,
  peeking 2–28 looks, carryover 0.25–0.75). Every planned failure mode that has
  a range is swept automatically. Sweep points equal to the spec's default
  intensity reuse the matching `run_simulation` grid row when `grid_results`
  is passed (no duplicate simulation); the remaining points run in the same
  memory-capped worker pool as the grid. Output columns: `design`, `failure`,
  `param`, `intensity`, `bias_pct`, `false_positive_rate`, `power`,
  `ci_coverage`, `breaks`, `reasons`.
- **Block-length sweep (`sweeps.sweep_block_days`).** Switchback × carryover at
  1, 2, 3 and 7-day blocks (only blocks with `days >= 2 * block`). When
  `grid_results` has the switchback × carryover row and the grid ran at the
  default block length, that row is reused for block 1. Runs in the same pool.

`plan.plan(values, nexus, log)` returns `Plan(designs, failures,
preferred_design, sweeps, rationale, notes, source, fallback_reason)`; code
validates that designs and failures are known and feasible and falls back to
`intake.plan_designs` + `GRID_FAILURES` on failure. Plan sets no spec settings:
block length is tested by the block sweep, intensities by the failure sweeps.

## Change rule

Changing the contract needs a line in `HANDOFF.md` and the other person's OK at
the next handoff.

## Plug-in rules (Mon–Wed core)

These let the red team's AI-written modules be validated automatically:

1. Every design and every failure mode is a plug-in module with one fixed
   function signature.
2. The validation test (recovers the true effect with no failure, about 5%
   false positives under the null) is a function that can be called on any
   module.

## Plug-in signatures (approved 2026-12-15)

**Data passed between modules:** one DataFrame per simulated run, one row per
unit per day. Required columns: `unit_id` (user, seat), `cluster_id` (region,
account, team), `day`, `treated` (0/1), `outcome`. Modules may add columns but
must keep columns they don't recognise.

Columns were renamed by role (approved 2026-12-15): `region_id` → `cluster_id`,
`user_id` → `unit_id`, so regions and accounts (Demo 2) fit the same code.

**Design module** (`designs/<name>.py`)

```python
def assign(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> np.ndarray:
    """0/1 treatment per row (user-level, region × time block, ...)."""

def estimate(data: pd.DataFrame, alpha: float = 0.05) -> dict:
    """Keys: effect, se, ci_low, ci_high, p_value."""
```

Switchback clusters standard errors by cluster × time block.

**Failure module** (`failures/<name>.py`)

```python
def apply(data: pd.DataFrame, spec: dict, rng: np.random.Generator) -> pd.DataFrame:
    """Corrupt the data after assignment, before estimation."""

def looks(spec: dict) -> list[int]:  # optional; default = last day only
    """Days on which the analyst checks results (used by peeking)."""
```

**Validation** (callable on any module)

```python
def validate_design(design, spec=None, n_runs=500, seed=42) -> dict:
    """No failure: bias < 5%, CI coverage 93–97%, null false-positive rate 3–7%."""

def validate_failure(failure, design, spec=None, seed=42) -> dict:
    """Runs, keeps the columns, and changes nothing at intensity 0."""
```

`spec` is merged over `VALIDATION_SPEC`. `validate_failure` needs a `design`
to assign treatment before it applies the failure. It runs no Monte Carlo, so
it takes no `n_runs`. A failure module must define `INTENSITY_KEY`, the spec
key that sets its strength (0 = off). (Signatures updated 2026-12-15 to match
`validation.py`; see `HANDOFF.md`.)