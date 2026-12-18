# 5. Issue time and label maturity

## Context

A forecast may only use data that was known when it was made.
FRED usually publishes the VIX of a day the next morning shortly after 9:30 New York time.
GitHub Actions often starts scheduled workflows late or skips them ([GitHub docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule), [community discussion](https://github.com/orgs/community/discussions/207346)).
My runs started 3–5 hours late, one was skipped.
Runs started with `workflow_dispatch` start within seconds.

## Decision

- Feature pipeline every day at 10:00 New York time
- Forecast as soon as the features of a day exist, only with data up to the previous close
- The Friday VIX often comes days later, the daily run picks it up
- A freshness check uses the NYSE calendar. 1 trading day behind is a warning, 2 fail the run. Only a warning at 1, the Friday VIX is late almost every week
- The time is set in New York time, so it stays the same in summer and winter
- Ingest only fetches days up to yesterday in New York time, a row of the running day could be intraday and would never be corrected (ADR 1)
- [cron-job.org](https://cron-job.org) starts the feature and training workflows with `workflow_dispatch`, no `schedule` in the workflows
- A copy of the jobs without the token is in [`.github/cron-job.org.crontab`](../../.github/cron-job.org.crontab)
- cron-job.org uses a fine-grained GitHub token for this repo only, with `Actions: write`. It expires after a year
- `vix` and `sp500` store `loaded_at`, the time a row was loaded for the first time
- Rows from the first backfill get the time of the backfill
- Training only uses rows with a label, so all 5 future days are known

## Consequences

- No data from the forecast period is used
- A late or skipped run does no harm, the next run fills the gap (ADR 1)
- A run that never starts fails nothing, the API marks the data as stale after 5 days and the UI shows a warning
- cron-job.org runs the schedule, the copy in the repo is updated by hand
- A leaked token can start, cancel or delete runs, but can't read code or secrets or reach Google Cloud
- The token has to be renewed once a year
