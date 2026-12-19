#set page(paper: "a4", margin: 2cm)
#set text(font: "Libertinus Serif", size: 11pt)
#set par(justify: true)
#set heading(numbering: "1.")

#let repo = "https://github.com/dominic-bieri/mlops"
#let file(path) = link(repo + "/blob/main/" + path, raw(path))
#let commit(hash) = link(repo + "/commit/" + hash, raw(hash))

#align(center)[
  #text(size: 18pt, weight: "bold")[MS4 Summary - S&P 500 Realized Volatility Forecast]
  #v(0.3em)
  #text(size: 12pt)[I.BA_MLOPS_MM.H26]
  #v(0.1em)
  #text(size: 10pt)[Dominic Bieri]
]

= What I achieved in this milestone

- *Works now:* The whole system runs live. Every day cron-job.org starts the feature pipeline, the inference forecasts the new day with `sp500-vol@champion` and the UI shows the forecast, the drift and the live error. The links are at the top of the README.
- *Changed since MS3:* The gate judges the eval model, and the served model is trained again on all labelled days (A1). The gate also checks the stressed days (B3). Every training run keeps its input for 90 days and stores its candidate, also when it is rejected (B1). The pipelines run the newest image that passed CI (A2).
- *Works now:* The live error. The UI draws the absolute error of each live forecast of the model and HAR-RV over time, and the table shows the live MAE of the current version (E2).
- *Changed:* I made the code simpler. All gate rules are in one file, #file("src/sp500_vol/training/gate.py"), and the live error in #file("src/sp500_vol/inference/live_error.py"). A loaded model version knows its `train_end`, drift reference and origin, so the inference and the API no longer read keys from `metadata.json`. The pipelines get BigQuery, the registry and the tracker as parameters, so the tests pass fakes and don't patch modules.
- *Works now:* The #link(repo + "/actions/runs/50360761749")[training run of 18.12] used all MS3 fixes and registered version 9. Its served model is trained until 2026-12-10, version 8 only until 2025-11-06. On the test window the eval model had an MAE of 3.39, HAR-RV 3.96 and version 8 3.40. On 19.12 I #link(repo + "/actions/runs/50468123977")[ran the training again] on the same snapshot. Version 10 has the same scores and is the first that also stores `data_end`. A new champion makes its first forecast after the next feature run with a new day (ADR 7), for version 10 the run of 19.12.
- *What it cost:* The live error of version 8 on 18.12, over 14 evaluated forecasts: model 5.58, HAR-RV 9.60, scaled VIX 4.85. The model beats HAR-RV live, but the scaled VIX was better.
- *After the tag:* I submit with the tag `ms4` and change no code after it. The pipelines keep running, so the UI shows newer days, versions and errors than this summary.
- *Risk:* The schedule runs on cron-job.org. The copy in the repo has to be updated by hand (E1).
- *Look at first:* the live UI with the table of all training runs, #file("src/sp500_vol/training/gate.py"), #file("docs/adr/0006-training-and-retraining.md") and #file("docs/adr/0007-inference.md").

= Response to MS3 reviews

More details are in the ADRs in #link(repo + "/tree/main/docs/adr")[`docs/adr`].

- *A3: Runs and model versions cannot be compared from outside* - Changed \
  The UI lists all training runs: snapshot, trees, test MAE of the model, the three baselines and the champion, and the registered version, with the version that makes the forecasts. The API reads them from Agent Platform Experiments with `/runs`, so the table is always current and needs no login. I did not add an exported table to the README, it would be outdated after the next monthly run. The README links the job summary of the run of 01.12. \
  Files: #file("src/sp500_vol/inference/api.py"), #file("ui/app.py"), #file("tests/test_api.py"), #file("README.md")
- *B1: The input of a rejected training run is deleted* - Changed (#commit("b2eaf7f"), #commit("c4f99fd")) \
  Every snapshot is kept for 90 days, the newest and those of registered versions forever. I did not add a protected list as Reviewer B suggested, the age from the name does the same without extra state. Before the gate each run stores `eval_model.txt` and `eval_metadata.json` in the model bucket and logs the folder as `candidate_uri`. It does this before it loads the champion, so a registry error can't lose the candidate. \
  Files: #file("src/sp500_vol/features/snapshots.py"), #file("src/sp500_vol/training/train.py"), #file("docs/adr/0002-feature-store.md")
- *A1: The served model never contains the newest 12 months* - Changed (#commit("bae663e"), #commit("e409a0e")) \
  As Reviewer A suggested: the gate only uses the eval model trained on train and val. After the gate the served model is trained with the same number of trees on all labelled days, HAR-RV and the VIX factor too, and `train_end` is its newest label day. The served model has no test score of its own, its score is the live error (ADR 6). The drift reference does not move with `train_end`: it stays at the end of the eval model's training days. With `train_end` the last 60 days would be almost inside the reference and the PSI would always be near 0. A new champion only forecasts days after its newest training data (`data_end`). Else a caught up day could overlap the labels it was trained on and its live error would look too good. Version 9 is the first served model of this kind, with `train_end` 2026-12-10. Version 10 also stores `data_end`. \
  Files: #file("src/sp500_vol/training/train.py"), #file("src/sp500_vol/common/registry.py"), #file("tests/test_predict.py")
- *B3: The gate looks only at the overall MAE* - Changed (#commit("247b505"), #commit("8dacade")) \
  Second condition: on the stressed test days (VIX above 20) the model's MAE must not be higher than HAR-RV's. I compare with HAR-RV and not with the scaled VIX, because HAR-RV is the success criterion (ADR 4) and the scaled VIX is only reported. A candidate may be up to 2 % worse than the champion. Near a tie the newer data wins. ADR 6 now names that monthly runs decide on overlapping test windows. So the champion's test MAE is a bit optimistic, the clean number is the live error. Version 9 passed the stressed check with 5.48 against 6.62 for HAR-RV, the scaled VIX had 5.47. \
  Files: #file("src/sp500_vol/training/gate.py"), #file("tests/test_gate.py"), #file("docs/adr/0006-training-and-retraining.md")
- *A2: Retraining depends on CI of the newest commit* - Changed (#commit("79c7851"), #commit("c4f99fd")) \
  CI tags an image as `main` only after the tests pass. The three pipelines pull `main` and log its digest in the job summary and in the run parameters. CI runs one push after the other, so `main` can't jump back to an older commit. \
  Files: #file(".github/workflows/ci.yml"), #file(".github/workflows/training-pipeline.yml")
- *E2: Live error of the served forecasts* - Changed (#commit("654e433"), #commit("87356c4"), #commit("f0d9fa8")) \
  `/live-error` gives the absolute error of each live forecast of the model and HAR-RV, once the label is known. The UI draws both over time. First I drew a rolling and then a running MAE, but a mean across versions hides the new version and two different live MAEs were confusing. `/model` gives the one live MAE, of the current version. Backfill forecasts are left out. The rule is in one module, the UI only draws it. \
  Files: #file("src/sp500_vol/inference/live_error.py"), #file("tests/test_api.py"), #file("ui/app.py")
- *B2: Snapshot before the freshness check* - Changed (#commit("a59f9ba")) \
  The feature run checks rows and freshness first. A stale run writes no table and no snapshot, so training can't read it. \
  Files: #file("src/sp500_vol/features/build.py"), #file("tests/test_build.py")
- *E1: Triggers under version control* - Partly \
  The cron-job.org jobs are now in the repo without the token. I keep cron-job.org, because GitHub `schedule` started my runs 3–5 hours late and skipped one (ADR 5). It is still a copy, so a change on cron-job.org has to be copied by hand. \
  Files: #file(".github/cron-job.org.crontab"), #file("docs/adr/0005-issue-time-and-label-maturity.md")
