# Live error: live forecasts against the realised volatility, backfill forecasts left out (ADR 7)

import pandas as pd

from sp500_vol.common.baselines import FORECASTS

# in evaluated live forecasts, about one trading month
WINDOW = 20
CURVE_LINES = ["model", "har_rv"]


# older rows have no backfill value, they are live
def is_backfill(predictions: pd.DataFrame) -> pd.Series:
    return predictions["backfill"].fillna(False).astype(bool)


def get_live(predictions: pd.DataFrame) -> pd.DataFrame:
    return predictions[~is_backfill(predictions)]


def get_evaluated(predictions: pd.DataFrame) -> pd.DataFrame:
    live = get_live(predictions)
    return live[live["actual"].notna()]


# mean per forecast, only this version
def get_live_mae(predictions: pd.DataFrame, version: str) -> tuple[int, dict[str, float | None]]:
    evaluated = get_evaluated(predictions)
    known = evaluated[evaluated["model_version"] == version]
    mae = {}
    for name in FORECASTS:
        errors = (known[name] - known["actual"]).abs()
        mean = errors.mean()
        mae[name] = None if pd.isna(mean) else float(mean)
    return len(known), mae


# rolling mean over the last WINDOW evaluated live forecasts, all versions
def get_live_error_curve(predictions: pd.DataFrame) -> pd.DataFrame:
    evaluated = get_evaluated(predictions)
    version = evaluated["model_version"]
    previous = version.shift()
    curve = pd.DataFrame({"date": evaluated["date"], "model_version": version})
    curve["new_version"] = previous.notna() & (version != previous)
    for name in CURVE_LINES:
        absolute = (evaluated[name] - evaluated["actual"]).abs()
        curve[name] = absolute.rolling(WINDOW).mean()
    curve = curve.dropna(subset=CURVE_LINES)
    return curve.reset_index(drop=True)
