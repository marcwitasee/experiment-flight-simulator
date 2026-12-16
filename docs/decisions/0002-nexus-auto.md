# 0002: Nexus Auto integration and LLM intake

- **Date:** 2026-12-14
- **Status:** superseded by [0003](0003-model-led-intake.md). The intake now
  uses model-led questions and a hosted key, and the manual fallback has been
  removed.

## Context

The buildathon demo needs an agent that interviews the user in chat (intake),
and the routing log must show which model ran each step. Nexus Auto is the
required routing layer; its API shape was an open question at kickoff.

## Decision

- **Nexus Auto via the OpenAI SDK** — base URL
  `https://api.fireworks.ai/inference/v1`, model `"auto"`, `FIREWORKS_API_KEY`
  from the environment or a gitignored `.env` file. The response's `model`
  field names the served model; standard `usage` gives token counts. Both feed
  `RoutingLog` directly.
- **LLM extracts, code decides** — the Parse step asks the model to fill a
  fixed JSON schema (change, metric, baseline, minimum effect, traffic,
  duration, unit, known risks, declined). Plain code validates the JSON, tracks
  missing fields, and picks each next question from fixed templates until every
  field is filled or the user declines (then defaults are used). Parse calls
  request JSON mode and retry once if the reply is prose. The model never
  invents schema, questions, or estimators.
- **Manual fallback stays** — without an API key the app shows the sidebar
  form, so demos, CI, and offline work never depend on a live API.

## Consequences

- The routing log answers the kickoff question: served model, seconds, and
  tokens per step, including failures.
- Tests run offline against a fake OpenAI-style client.
- Prompt engineering for extraction quality is the main remaining risk; the
  golden-question benchmark (build plan, Wed) is the check.
