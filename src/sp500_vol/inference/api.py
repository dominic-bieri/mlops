from datetime import date, datetime
from functools import lru_cache

import pandas as pd
from fastapi import FastAPI
from google.cloud import aiplatform
from pydantic import BaseModel

from sp500_vol.common.bigquery import BigQueryClient
from sp500_vol.common.config import get_gcp_project_id, get_gcp_region, get_git_commit
from sp500_vol.common.registry import MODEL_NAME, ModelRegistry, RegisteredModel
from sp500_vol.common.schema import (
    DRIFT_TABLE,
    FEATURES_TABLE,
    LABEL_COLUMN,
    NEW_YORK,
    PREDICTIONS_TABLE,
)
from sp500_vol.inference.live_error import (
    WINDOW,
    get_live_error_curve,
    get_live_stats,
    is_backfill,
    to_optional,
)

# a weekend plus a Monday holiday, a day arrives the next morning
MAX_AGE_DAYS = 5
# Agent Platform Experiments -> /runs
RUN_COLUMNS = {
    "run_name": "run",
    "param.snapshot": "snapshot",
    "param.trees": "trees",
    "param.model_version": "version",
    "metric.model_test_mae": "model",
    "metric.har_rv_test_mae": "har_rv",
    "metric.rv_20d_test_mae": "rv_20d",
    "metric.vix_scaled_test_mae": "vix_scaled",
    "metric.current_test_mae": "champion",
}


class PredictionRow(BaseModel):
    date: date
    model: float
    rv_20d: float
    har_rv: float
    vix_scaled: float
    vix: float
    model_version: str
    predicted_at: datetime
    actual: float | None
    backfill: bool


class LiveErrorRow(BaseModel):
    date: date
    model_version: str
    new_version: bool
    model: float
    har_rv: float


class LiveError(BaseModel):
    window: int
    rows: list[LiveErrorRow]


class RunRow(BaseModel):
    run: str
    snapshot: str
    trees: int
    model: float | None
    har_rv: float | None
    rv_20d: float | None
    vix_scaled: float | None
    champion: float | None
    version: str | None


class ModelInfo(BaseModel):
    model_version: str
    run: str
    snapshot: str
    training_commit: str
    train_end: date
    test_mae: dict[str, float]
    live_days: int
    live_mae: dict[str, float | None]
    live_forecasts: int
    live_since: date | None
    drifted: list[str]
    api_commit: str
    stale: bool


app = FastAPI(title="S&P 500 volatility forecast")


@lru_cache
def bq() -> BigQueryClient:
    return BigQueryClient()


def table(name: str) -> str:
    return bq().get_table_id(name)


def read_predictions() -> pd.DataFrame:
    sql = (
        f"SELECT p.*, f.{LABEL_COLUMN} AS actual FROM `{table(PREDICTIONS_TABLE)}` p "
        f"LEFT JOIN `{table(FEATURES_TABLE)}` f USING (date) ORDER BY date"
    )
    return bq().query(sql)


def read_drift() -> pd.DataFrame:
    return bq().query(f"SELECT * FROM `{table(DRIFT_TABLE)}`")


# only the newest PSI of this version counts
def get_drifted(drift: pd.DataFrame, version: str) -> list[str]:
    rows = drift[drift["model_version"] == version]
    newest = rows[rows["date"] == rows["date"].max()]
    return newest.loc[newest["psi"] > newest["threshold"], "feature"].tolist()


def read_runs() -> pd.DataFrame:
    project = get_gcp_project_id()
    region = get_gcp_region()
    aiplatform.init(project=project, location=region)
    return aiplatform.get_experiment_df(MODEL_NAME)


def get_runs(experiments: pd.DataFrame) -> pd.DataFrame:
    df = experiments.reindex(columns=[*RUN_COLUMNS, "metric.test_mae"])
    # older runs logged the model MAE as test_mae
    old_mae = df["metric.test_mae"]
    df["metric.model_test_mae"] = df["metric.model_test_mae"].fillna(old_mae)
    df = df[list(RUN_COLUMNS)].rename(columns=RUN_COLUMNS)
    for name in ["model", "har_rv", "rv_20d", "vix_scaled", "champion"]:
        df[name] = df[name].map(to_optional)
    return df.sort_values("run", ascending=False)


# a version never changes
@lru_cache
def get_model(version: str) -> RegisteredModel:
    registered = ModelRegistry().load(version)
    if registered is None:
        raise RuntimeError(f"no model {version}")
    return registered


def is_stale(newest: date, today: date) -> bool:
    return (today - newest).days > MAX_AGE_DAYS


# the batch job makes the forecast, the predictions table is the log (ADR 7)
@app.get("/predictions")
def predictions() -> list[PredictionRow]:
    df = read_predictions()
    df["actual"] = df["actual"].map(to_optional)
    df["backfill"] = is_backfill(df)
    records = df.to_dict("records")
    return [PredictionRow(**row) for row in records]


@app.get("/model")
def model() -> ModelInfo:
    rows = read_predictions()
    newest = rows.iloc[-1]
    version = newest["model_version"]
    registered = get_model(version)
    live = get_live_stats(rows, version)
    drift = read_drift()
    today = datetime.now(NEW_YORK).date()
    return ModelInfo(
        model_version=version,
        run=registered.run,
        snapshot=registered.snapshot,
        training_commit=registered.git_commit,
        train_end=registered.train_end,
        test_mae=registered.test_mae,
        live_days=live.evaluated,
        live_mae=live.mae,
        live_forecasts=live.forecasts,
        live_since=live.since,
        drifted=get_drifted(drift, version),
        api_commit=get_git_commit(),
        stale=is_stale(newest["date"], today),
    )


@app.get("/live-error")
def live_error() -> LiveError:
    predictions = read_predictions()
    curve = get_live_error_curve(predictions)
    rows = curve.to_dict("records")
    return LiveError(window=WINDOW, rows=rows)


@app.get("/runs")
def runs() -> list[RunRow]:
    experiments = read_runs()
    df = get_runs(experiments)
    records = df.to_dict("records")
    rows = []
    for record in records:
        # not registered
        if record["version"] == "none":
            record["version"] = None
        rows.append(RunRow(**record))
    return rows
