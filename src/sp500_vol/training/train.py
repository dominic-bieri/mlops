import logging
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import lightgbm as lgb
import numpy as np
import pandas as pd
from google.cloud import aiplatform

from sp500_vol.common.baselines import get_baselines, get_forecasts
from sp500_vol.common.bigquery import BigQueryClient
from sp500_vol.common.config import get_git_commit, get_image, is_github_actions
from sp500_vol.common.log import github_summary, github_table, setup_logging
from sp500_vol.common.registry import CHAMPION, MODEL_NAME, ModelRegistry
from sp500_vol.common.schema import FEATURE_COLUMNS, LABEL_COLUMN, SNAPSHOT_PREFIX
from sp500_vol.training.gate import (
    VIX_STRESSED,
    GateDecision,
    check_gate,
    get_test_mae,
    is_stressed,
)
from sp500_vol.training.model import fit_model, refit_model, split

logger = logging.getLogger(__name__)


# Agent Platform Experiments: aiplatform in GitHub Actions, a fake in the tests
class Tracker(Protocol):
    def init(self, **kwargs: Any) -> None: ...

    def start_run(self, run: str) -> AbstractContextManager: ...

    def log_params(self, params: dict) -> None: ...

    def log_metrics(self, metrics: dict) -> None: ...


@dataclass
class TrainingResult:
    eval_model: lgb.LGBMRegressor
    labelled: pd.DataFrame
    params: dict
    test: pd.DataFrame
    metadata: dict
    errors_by_year: pd.DataFrame


def format_mae(mae: dict) -> str:
    if not mae:
        return "none"
    parts = []
    for name, value in mae.items():
        parts.append(f"{name} {value:.4f}")
    return ", ".join(parts)


def get_errors(df: pd.DataFrame, booster: lgb.Booster, baselines: dict) -> pd.DataFrame:
    return get_forecasts(df, booster, baselines).sub(df[LABEL_COLUMN], axis=0).abs()


def get_errors_by_year(errors: pd.DataFrame, df: pd.DataFrame, split_name: str) -> pd.DataFrame:
    errors = errors.copy()
    errors["split"] = split_name
    errors["year"] = pd.to_datetime(df["date"]).dt.year
    errors["days"] = np.where(is_stressed(df), "stressed", "calm")
    groups = errors.groupby(["split", "year", "days"])
    table = groups.mean().round(2)
    table["n"] = groups.size()
    return table.reset_index()


def get_windows(train: pd.DataFrame, val: pd.DataFrame, test: pd.DataFrame) -> dict:
    windows: dict[str, str | int] = {}
    for name, df in [("train", train), ("val", val), ("test", test)]:
        windows[f"{name}_start"] = str(df["date"].min())
        windows[f"{name}_end"] = str(df["date"].max())
        windows[f"{name}_rows"] = len(df)
    return windows


def train_and_evaluate(features: pd.DataFrame, snapshot: str) -> TrainingResult:
    labelled = features.dropna(subset=[LABEL_COLUMN])
    train, val, test = split(features)

    # fitted on train, val only chooses the trees (ADR 4)
    tuned = fit_model(train, val)
    val_errors = get_errors(val, tuned.booster_, get_baselines(train))

    train_val = pd.concat([train, val])
    eval_model = refit_model(train_val, tuned.best_iteration_)
    eval_baselines = get_baselines(train_val)
    test_errors = get_errors(test, eval_model.booster_, eval_baselines)
    val_by_year = get_errors_by_year(val_errors, val, "val")
    test_by_year = get_errors_by_year(test_errors, test, "test")
    errors_by_year = pd.concat([val_by_year, test_by_year], ignore_index=True)
    logger.info("mae per year:\n%s", errors_by_year.to_string(index=False))
    params = {
        "snapshot": snapshot,
        "git_commit": get_git_commit(),
        "image": get_image(),
        **get_windows(train, val, test),
        "features": ",".join(FEATURE_COLUMNS),
        "trees": tuned.best_iteration_,
        "learning_rate": eval_model.learning_rate,
        "num_leaves": eval_model.num_leaves,
        "min_child_samples": eval_model.min_child_samples,
    }
    test_mae, stressed_mae = get_test_mae(test, test_errors)
    train_end = train_val["date"].max()
    metadata = {
        "train_end": str(train_end),
        "test_mae": test_mae,
        "stressed_mae": stressed_mae,
        **eval_baselines,
    }
    test_text = format_mae(test_mae)
    stressed_text = format_mae(stressed_mae)
    logger.info("test mae: %s", test_text)
    logger.info("stressed mae: %s", stressed_text)
    return TrainingResult(eval_model, labelled, params, test, metadata, errors_by_year)


def refit_and_register(registry: ModelRegistry, result: TrainingResult, run_name: str) -> str:
    params = result.params
    test_mae = result.metadata["test_mae"]["model"]
    har_mae = result.metadata["test_mae"]["har_rv"]
    description = (
        f"run {run_name}, commit {params['git_commit']}, snapshot {params['snapshot']}, "
        f"test MAE {test_mae:.4f}, HAR-RV {har_mae:.4f}"
    )
    labels = {
        "run": run_name,
        "git_commit": params["git_commit"],
        "snapshot": params["snapshot"],
    }
    # only after the gate, test_mae stays from the eval model (ADR 6)
    served_model = refit_model(result.labelled, params["trees"])
    newest_label_day = result.labelled["date"].max()
    served_baselines = get_baselines(result.labelled)
    metadata = result.metadata.copy()
    # drift reference (ADR 7)
    metadata["eval_train_end"] = result.metadata["train_end"]
    metadata["train_end"] = str(newest_label_day)
    metadata.update(served_baselines)
    return registry.register(served_model, metadata, run_name, description, labels)


def notify(
    result: TrainingResult,
    run_name: str,
    candidate_uri: str,
    decision: GateDecision,
    model_version: str | None,
) -> None:
    test_mae = format_mae(result.metadata["test_mae"])
    stressed_mae = format_mae(result.metadata["stressed_mae"])
    champion_mae = decision.champion_mae
    champion_text = "none" if champion_mae is None else f"{champion_mae:.4f}"
    gate_text = "Gate: all conditions passed"
    if decision.failed:
        gate_text = "Gate failed: " + ", ".join(decision.failed)
    details = [
        gate_text,
        f"Test MAE: {test_mae}, champion {champion_text}",
        f"Stressed MAE (VIX above {VIX_STRESSED}): {stressed_mae}",
        f"Run: {run_name}",
        f"Candidate: {candidate_uri}",
    ]
    if model_version is None:
        github_summary("🔴 Training: no new model", ["Champion unchanged", *details])
    else:
        github_summary(
            "🟢 Training: new model registered", [f"Version {model_version} is champion", *details]
        )
    github_summary("Parameters", [f"{key}: {value}" for key, value in result.params.items()])
    github_table(
        f"MAE per year on calm and stressed days (VIX above {VIX_STRESSED})",
        result.errors_by_year,
    )


def track_and_register(result: TrainingResult, registry: ModelRegistry, tracker: Tracker) -> None:
    tracker.init(experiment=MODEL_NAME, experiment_tensorboard=False)
    run_name = datetime.now(UTC).strftime("run-%Y%m%d-%H%M%S")
    test_mae = result.metadata["test_mae"]
    stressed_mae = result.metadata["stressed_mae"]

    champion = registry.load(CHAMPION, eval_model=True)
    decision = check_gate(test_mae, stressed_mae, champion, result.test, datetime.now(UTC))

    with tracker.start_run(run_name):
        # before the gate, rejected candidates too (ADR 2)
        candidate_uri = registry.store_candidate(result.eval_model, result.metadata, run_name)
        tracker.log_params(result.params)
        tracker.log_params({"candidate_uri": candidate_uri})
        metrics = {}
        for name, mae in test_mae.items():
            metrics[f"{name}_test_mae"] = mae
        for name, mae in stressed_mae.items():
            metrics[f"{name}_stressed_mae"] = mae
        # key kept for older runs
        if decision.champion_mae is not None:
            metrics["current_test_mae"] = decision.champion_mae
        tracker.log_metrics(metrics)

        model_version: str | None = None
        if not decision.failed:
            model_version = refit_and_register(registry, result, run_name)
        tracker.log_params({"model_version": model_version or "none"})

    notify(result, run_name, candidate_uri, decision, model_version)


def main() -> None:
    bq = BigQueryClient()
    snapshot = bq.get_latest_snapshot(SNAPSHOT_PREFIX)
    features = bq.read_table(snapshot)
    result = train_and_evaluate(features, snapshot)

    # local code may not be committed (ADR 2)
    if not is_github_actions():
        logger.info("local run, nothing logged or registered")
        return
    # ModelRegistry sets project and region for aiplatform
    track_and_register(result, ModelRegistry(), aiplatform)


if __name__ == "__main__":
    setup_logging()
    main()
