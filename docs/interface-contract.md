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
`novelty_half_life`, `carryover`, `block_days`, `metric_type`

- `block_days` — switchback block length in days (optional, default 1).
- `metric_type` — `count` | `binary` | `amount` (optional; MVP is `count` only).
- `baseline` is per unit per day (intake converts the user's stated period via
  `to_daily`; see `HANDOFF.md`).
- `peek_daily` — number of looks for the peeking failure; intake defaults to 7.

### Real vs placeholder cells

`user_level`, `switchback`, and `geo` run the real engine for `none`,
`spillover`, `srm`, `peeking`, and `carryover`. `cuped` and `novelty` still
return the stub's placeholder numbers. `is_simulated(design, failure)` in
`simulation.py` reports which is which.

The app's results grid runs `GRID_FAILURES` = `none`, `spillover`, `peeking`,
`carryover`. `srm` stays a module but is shown as a guardrails note under the
recommendation, not as a grid column; `novelty` is cut. `run_simulation`
still accepts every name in `FAILURES`.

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