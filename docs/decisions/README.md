# Decision records

One short file per meaningful decision, named `NNNN-short-title.md`:

```markdown
# NNNN: Decision title

- **Date:** YYYY-MM-DD
- **Status:** proposed | accepted | superseded

## Context

## Decision

## Consequences
```

## Records

- [0001](0001-stack.md) — Stack: Python, Streamlit, Nexus Auto
- [0002](0002-nexus-auto.md) — Nexus Auto integration and LLM intake (superseded by 0003)
- [0003](0003-model-led-intake.md) — Model-led chat intake, hosted key, no manual fallback (intake schema and failure selection superseded by 0004)
- [0004](0004-facts-intake-and-plan-agent.md) — Facts-only intake and LLM Plan agent
