import numpy as np
import pandas as pd
from live_error import get_live_error


def make_predictions(versions: list[str]) -> pd.DataFrame:
    dates = pd.bdate_range("2026-10-01", periods=30).strftime("%Y-%m-%d")
    realised = 20.0
    model_error = [100.0] * 3 + list(range(25)) + [0.0] * 2
    return pd.DataFrame(
        {
            "date": dates,
            "model": [realised + error for error in model_error],
            "har_rv": [realised + 100.0] * 3 + [realised + 2.0] * 27,
            "actual": [realised] * 28 + [np.nan] * 2,
            "backfill": [True] * 3 + [False] * 27,
            "model_version": ["7"] * 3 + versions + ["9"] * 2,
        }
    )


def test_rolling_mae_over_live_days_across_versions() -> None:
    predictions = make_predictions(["8"] * 12 + ["9"] * 13)

    error = get_live_error(predictions)

    assert error["date"].tolist() == predictions["date"].iloc[22:28].tolist()
    assert error["model"].tolist() == [9.5, 10.5, 11.5, 12.5, 13.5, 14.5]
    assert error["har_rv"].tolist() == [2.0] * 6


def test_marks_version_changes_on_the_curve() -> None:
    predictions = make_predictions(["8"] * 21 + ["9"] * 4)

    error = get_live_error(predictions)

    assert error["model_version"].tolist() == ["8", "8", "9", "9", "9", "9"]
    assert error["new_version"].tolist() == [False, False, True, False, False, False]


def test_empty_before_20_evaluated_live_days() -> None:
    predictions = make_predictions(["8"] * 25).head(22)

    error = get_live_error(predictions)

    assert error.empty
