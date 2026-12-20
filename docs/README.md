# Preflight Lab docs

Index of the documentation. Everything here describes the final submitted
build unless a dated run report says otherwise.

## Current docs

| File | What it covers |
| --- | --- |
| [spec.md](spec.md) | One-page product spec: pitch, demo scenarios, intake, designs, failure modes, outputs, agent flow, evaluation |
| [build-plan.md](build-plan.md) | Roles, day-by-day schedule, testing plan, evaluation plan, stretch features, pre-submit checklist |
| [interface-contract.md](interface-contract.md) | `run_simulation` signature, spec keys, returned columns, sweep layers, plug-in rules and signatures |
| [plain-language.md](plain-language.md) | Wording and verdict rules for the results page (labels, numbers, cell verdicts, legend, recommendation template) |
| [red-team-spec.md](red-team-spec.md) | Red team agent: propose → write → validate → score → fix suggestion |
| [benchmark-scenarios.md](benchmark-scenarios.md) | The 17 hand-labelled S1–S17 evaluation scenarios and answer key |
| [held-out-scenarios.md](held-out-scenarios.md) | The locked H1–H5 held-out cases (real published experiments) and answer key |
| [test-cases.md](test-cases.md) | Manual paste-and-check app test cases (TC1–TC6) |
| [demo-script.md](demo-script.md) | 2–3 minute demo video script, six beats, with the final benchmark numbers |
| [marketplace-cases.md](marketplace-cases.md) | Research notes: published marketplace interference and switchback / cluster cases |
| [backlog.md](backlog.md) | Open items, decisions needed, and benchmark findings |
| [decisions/](decisions/) | Short decision records (ADR-style) |
| [mockups/](mockups/) | Results-page mockups: `final-product-red-team.png`, `crash-test-breakeven.png` |
| [archive/](archive/) | Superseded planning notes kept for history |

## Benchmark and run reports

| Folder | Contents |
| --- | --- |
| [benchmarks/](benchmarks/) | Dated S1–S17 comparison reports + raw JSON + run logs/notes, the LLM-judge cross-check, and the held-out H1–H5 report + raw JSON + run log |
| [runs/](runs/) | Dated app run records: engine number audit, golden-set run, deployed check, live smoke test |

Dated reports are historical records; do not edit their numbers. The latest
S1–S17 run is the one referenced in the [README](../README.md) Evaluation
section.

## Repo-level docs

- [README.md](../README.md) — overview, how to run, evaluation summary, project layout
- [HANDOFF.md](../HANDOFF.md) — shift-by-shift handoff log (newest first)
