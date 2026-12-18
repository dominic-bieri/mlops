import pandas as pd

# in evaluated live forecasts, about one trading month
WINDOW = 20
ERROR_LINES = ["model", "har_rv"]


# the first version is not marked
def get_live_error(predictions: pd.DataFrame) -> pd.DataFrame:
    is_live = ~predictions["backfill"].astype(bool)
    has_label = predictions["actual"].notna()
    live = predictions[is_live & has_label]

    version = live["model_version"]
    previous = version.shift()
    error = pd.DataFrame({"date": live["date"], "model_version": version})
    error["new_version"] = previous.notna() & (version != previous)
    for name in ERROR_LINES:
        absolute = (live[name] - live["actual"]).abs()
        error[name] = absolute.rolling(WINDOW).mean()
    error = error.dropna(subset=ERROR_LINES)
    return error.reset_index(drop=True)
