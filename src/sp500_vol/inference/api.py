from datetime import date, datetime
from functools import lru_cache

import pandas as pd
from fastapi import FastAPI
from pydantic import BaseModel

from sp500_vol.common.bigquery import BigQueryClient
from sp500_vol.common.config import get_git_commit
from sp500_vol.common.registry import ModelRegistry, RegisteredModel
from sp500_vol.common.schema import (
    DRIFT_TABLE,
    FEATURES_TABLE,
    LABEL_COLUMN,
    NEW_YORK,
    PREDICTIONS_TABLE,
)
from sp500_vol.inference.live_error import (
    get_live,
    get_live_error_curve,
    get_live_mae,
    is_backfill,
)

# a weekend plus a Monday holiday, a day arrives the next morning
MAX_AGE_DAYS = 5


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


# a version never changes
@lru_cache
def get_model(version: str) -> RegisteredModel:
    registered = ModelRegistry().load(version)
    if registered is None:
        raise RuntimeError(f"no model {version}")
    return registered


def is_stale(newest: date, today: date) -> bool:
    return (today - newest).days > MAX_AGE_DAYS


def to_optional(value: float) -> float | None:
    return None if pd.isna(value) else float(value)


# the batch job makes the forecast, the predictions table is the log (ADR 7)
@app.get("/predictions")
def predictions() -> list[PredictionRow]:
    df = read_predictions()
    df["actual"] = df["actual"].map(to_optional)
    df["backfill"] = is_backfill(df)
    return [PredictionRow(**row) for row in df.to_dict("records")]


@app.get("/model")
def model() -> ModelInfo:
    rows = read_predictions()
    newest = rows.iloc[-1]
    version = newest["model_version"]
    registered = get_model(version)
    live_days, live_mae = get_live_mae(rows, version)
    live = get_live(rows)
    live_since = None
    if not live.empty:
        live_since = live["date"].min()
    return ModelInfo(
        model_version=version,
        run=registered.run,
        snapshot=registered.snapshot,
        training_commit=registered.git_commit,
        train_end=registered.train_end,
        test_mae=registered.test_mae,
        live_days=live_days,
        live_mae=live_mae,
        live_forecasts=int((live["model_version"] == version).sum()),
        live_since=live_since,
        drifted=get_drifted(read_drift(), version),
        api_commit=get_git_commit(),
        stale=is_stale(newest["date"], datetime.now(NEW_YORK).date()),
    )


# for the UI chart, the API computes it so UI and /model use the same rule (ADR 7)
@app.get("/live-error")
def live_error() -> list[LiveErrorRow]:
    curve = get_live_error_curve(read_predictions())
    return [LiveErrorRow(**row) for row in curve.to_dict("records")]
