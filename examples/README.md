# Pre-computed demo examples

Snapshots loaded by the **pre-computed example** buttons on the app's landing
page. Each JSON file is one real run of the app pipeline — scripted intake,
Plan, 200-run simulation + sweeps + block sweep, Recommend, second-opinion
Review, and the red team — produced locally with live Nexus Auto calls by
`scripts/build_demo_examples.py`.

- `s1-delivery-fee.json` — S1, delivery-fee marketplace (shared drivers →
  switchback). Uses the demo script's S1 answer that the fee can be turned on
  per customer, so the split-people design appears in the crash test.
- `s5-saas-accounts.json` — S5, B2B SaaS upgrades by company account (shared
  seats → cluster test).

Loading a snapshot makes **no model or simulation calls**: the results page
renders from the stored frames, card, review, routing log and red-team report.
That makes the examples instant and identical on Streamlit Community Cloud.
The page labels them "Pre-computed example — a full real run saved on …".

Regenerate (needs `FIREWORKS_API_KEY` in the environment or `.env`, from the
repo root):

```bash
PYTHONPATH=src .venv/bin/python scripts/build_demo_examples.py
PYTHONPATH=src .venv/bin/python scripts/build_demo_examples.py --only S1
```

The snapshots are plain data files; keep them in the repo so the Cloud
deployment can load them.
