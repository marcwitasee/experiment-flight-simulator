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
`novelty_half_life`, `carryover`

### `designs` values

`user_level` | `switchback` | `geo` | `cuped`

### `failures` values

`none` | `spillover` | `srm` | `peeking` | `novelty` | `carryover`

### Returned columns

`design`, `failure`, `n_runs`, `true_effect`, `mean_estimate`, `bias_pct`,
`false_positive_rate`, `power`, `ci_coverage`, `runtime_s`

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
