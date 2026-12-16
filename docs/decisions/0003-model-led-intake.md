# 0003: Model-led chat intake, hosted key, no manual fallback

- **Date:** 2026-12-15
- **Status:** accepted (supersedes [0002](0002-nexus-auto.md))

## Context

ADR 0002 had code pick each intake question from fixed templates, used a
smaller schema (including `known_risks`), and kept a sidebar form as a manual
fallback when no API key was set. Live testing showed that fixed templates
could not handle contradictions, such as the metric changing between turns. The
two-stage UI (chat intake, then a results workspace) also left no place for a
sidebar form.

## Decision

- **Nexus Auto via the OpenAI SDK (unchanged from 0002).** The base URL is
  `https://api.fireworks.ai/inference/v1` and the model is `"auto"`. The
  response's `model` field and `usage` feed `RoutingLog`.
- **The API key is hosted by the app.** `find_api_key` reads
  `FIREWORKS_API_KEY` from Streamlit secrets first, then from the environment,
  then from a gitignored `.env` file.
- **The model leads the interview and code validates it.** Each Parse call
  returns JSON with `fields`, `declined`, `conflicts`, `reply`, and `ready`. The
  model chooses the next question and flags contradictions. Plain code still:
  - validates and coerces every value;
  - tracks pending and declined fields;
  - keeps a conflicting field unchanged until the user resolves it;
  - labels defaults;
  - shows the confirm card only when every field is resolved and no conflict
    is open.

  Template questions remain only as a fallback, for when the model's reply is
  empty or claims completion too early. Parse requests JSON mode and retries
  once if the reply is prose. The model never invents numbers, schema, or
  estimators.
- **The schema now covers every confirm-card field:**
  - `business_type`, `change`, `metric`, `metric_unit`, `metric_type`;
  - `baseline` and `baseline_period`;
  - `minimum_effect_pct`;
  - `experiment_unit`, `n_units`, `n_clusters`, `units_per_cluster`;
  - `duration_days`.

  `known_risks` is removed, and every run evaluates all failure modes.
- **There is no manual fallback.** Without a key, the app shows an error and
  stops. The Recommend step keeps a deterministic fallback for failed model
  calls.

## Consequences

- Demos depend on a working key and a reachable Nexus endpoint. CI and the
  test suite stay offline because they use fake OpenAI-style clients.
- Extraction quality now depends on how well the model follows the prompt as
  well as on the schema. The golden-question benchmark (build plan) is still
  the check.
- The routing log still shows the served model, seconds, and tokens for every
  Parse and Recommend call.
