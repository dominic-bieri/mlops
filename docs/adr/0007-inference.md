# 7. Inference and serving

## Context

One forecast per trading day, after the feature pipeline.
The UI must be public and cost nothing when nobody looks. An Agent Platform endpoint costs about USD 70 per month.

## Decision

- Batch prediction only, because the forecast needs no input from the request and changes once a day
- Own workflow `inference-pipeline`, started by the feature pipeline with `workflow_dispatch`. `workflow_run` is not possible, Google only accepts tokens from `push`, `schedule` and `workflow_dispatch`
- One row in `predictions` per feature day after the newest training data of the champion (`data_end`), the first champion after `train_end`. A missed run is caught up
- Days before the first live forecast are marked `backfill`. They are the test window of the first champion, forecast later, so the chart has history. The live MAE leaves them out
- Features come from the `features` table, the same values as in training
- Baselines are fitted at training and saved in `metadata.json` next to the model
- Drift is the PSI per feature, last 60 days against the training days of the eval model (`eval_train_end`). Retraining stays monthly (ADR 6)
- Warning when the PSI is above the 95th percentile of all 60-day windows in training. A fixed 0.25 warned in 57–100 % of past windows, because volatility comes in regimes. So a calm or crisis phase like in training gives no warning
- For live errors the API joins `predictions` with the label in `features`, once it is known
- The API is FastAPI on Cloud Run and serves `predictions`, the registry entry of the model version and all training runs from Experiments
- The UI is Streamlit as a second Cloud Run service and only calls the API
- `/live-error` serves the absolute error of each known live forecast, model and HAR-RV, the UI only draws it
- Both scale from 0 to 1 instance
- Deploy on every push to `main`. New revision without traffic, smoke test, then all traffic
- The smoke test checks the commit and a forecast, not the champion version. The API shows the version of the newest forecast, it changes with the next feature run

![Drift check with PSI](../media/Drift_PSI.png)

## Consequences

- No cost when idle, the first request waits for the cold start of both services
- An open UI tab keeps the CPU billed, the free tier covers about 50 hours per month
- A new champion shows its first forecast after the next feature run
- A failed inference run only turns its own badge red, not the feature run
- The first deploy fails because `predictions` is empty. Run the feature pipeline once, then run the deploy job again
- A champion without `metadata.json` can't be served
- Days between `train_end` and `data_end` that a new champion would catch up stay without forecast
- The live error uses the current label formula, a changed formula changes it too
