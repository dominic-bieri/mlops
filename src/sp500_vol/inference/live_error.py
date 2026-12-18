from dataclasses import dataclass
from datetime import date

import pandas as pd

from sp500_vol.common.baselines import FORECASTS

# in evaluated live forecasts, about one trading month
WINDOW = 20
CURVE_LINES = ["model", "har_rv"]


@dataclass
class LiveStats:
    forecasts: int
    evaluated: int
    mae: dict[str, float | None]
    since: date | None


def to_optional(value: float) -> float | None:
    return None if pd.isna(value) else float(value)


# older rows have no backfill value, they are live
def is_backfill(predictions: pd.DataFrame) -> pd.Series:
    return predictions["backfill"].fillna(False).astype(bool)


def get_live(predictions: pd.DataFrame) -> pd.DataFrame:
    return predictions[~is_backfill(predictions)]


def get_live_stats(predictions: pd.DataFrame, version: str) -> LiveStats:
    live = get_live(predictions)
    since = None
    if not live.empty:
        since = live["date"].min()
    of_version = live[live["model_version"] == version]
    evaluated = of_version[of_version["actual"].notna()]
    mae = {}
    for name in FORECASTS:
        errors = (evaluated[name] - evaluated["actual"]).abs()
        mean = errors.mean()
        mae[name] = to_optional(mean)
    return LiveStats(len(of_version), len(evaluated), mae, since)


def get_live_error_curve(predictions: pd.DataFrame) -> pd.DataFrame:
    live = get_live(predictions)
    evaluated = live[live["actual"].notna()]
    version = evaluated["model_version"]
    previous = version.shift()
    curve = pd.DataFrame({"date": evaluated["date"], "model_version": version})
    curve["new_version"] = previous.notna() & (version != previous)
    for name in CURVE_LINES:
        absolute = (evaluated[name] - evaluated["actual"]).abs()
        curve[name] = absolute.rolling(WINDOW).mean()
    curve = curve.dropna(subset=CURVE_LINES)
    return curve.reset_index(drop=True)
