from datetime import UTC, datetime, timedelta

import lightgbm as lgb
import pytest
from fake_data import make_features
from sklearn.metrics import mean_absolute_error

from sp500_vol.common.registry import RegisteredModel
from sp500_vol.common.schema import FEATURE_COLUMNS, LABEL_COLUMN
from sp500_vol.training.model import refit_model
from sp500_vol.training.train import (
    MAX_MODEL_AGE,
    get_current_mae,
    get_failed_conditions,
    get_windows,
)


@pytest.mark.parametrize(
    ("test_mae", "har_mae", "stressed_mae", "stressed_har_mae", "current_mae", "expected"),
    [
        (2.88, 3.28, 4.00, 4.50, None, []),
        (2.88, 3.28, 4.00, 4.50, 2.86, []),
        (3.30, 3.28, 4.00, 4.50, None, ["test MAE not below HAR-RV"]),
        (3.28, 3.28, 4.00, 4.50, None, ["test MAE not below HAR-RV"]),
        (2.88, 3.28, 4.60, 4.50, None, ["stressed MAE above HAR-RV"]),
        (2.88, 3.28, 4.50, 4.50, None, []),
        (1.02, 3.28, 4.00, 4.50, 1.00, []),
        (1.021, 3.28, 4.00, 4.50, 1.00, ["test MAE more than 2 % above champion"]),
        (3.30, 3.25, 4.00, 4.50, 3.50, ["test MAE not below HAR-RV"]),
    ],
    ids=[
        "no champion, all pass",
        "close to champion, all pass",
        "loses to HAR",
        "tie with HAR",
        "loses to HAR on stressed days",
        "tie with HAR on stressed days",
        "2 % above champion",
        "2.1 % above champion",
        "beats champion, loses to HAR",
    ],
)
def test_failed_conditions(
    test_mae: float,
    har_mae: float,
    stressed_mae: float,
    stressed_har_mae: float,
    current_mae: float | None,
    expected: list[str],
) -> None:
    failed = get_failed_conditions(test_mae, har_mae, stressed_mae, stressed_har_mae, current_mae)

    assert failed == expected


def make_current(booster: lgb.Booster, age: timedelta) -> RegisteredModel:
    return RegisteredModel("3", {}, datetime.now(UTC) - age, {}, booster)


def test_current_mae_on_new_test() -> None:
    model = refit_model(make_features(500, seed=1), trees=30)
    test = make_features(200, seed=2)

    current_mae = get_current_mae(make_current(model.booster_, timedelta(days=30)), test)

    expected = mean_absolute_error(test[LABEL_COLUMN], model.predict(test[FEATURE_COLUMNS]))
    assert current_mae == pytest.approx(expected)


def test_no_current_model() -> None:
    assert get_current_mae(None, make_features(10, seed=1)) is None


def test_old_current_model_does_not_count() -> None:
    model = refit_model(make_features(500, seed=1), trees=30)
    current = make_current(model.booster_, MAX_MODEL_AGE + timedelta(days=1))

    assert get_current_mae(current, make_features(200, seed=2)) is None


def test_windows_name_dates_and_rows() -> None:
    features = make_features(30, seed=1, start="2026-01-01")

    windows = get_windows(features[:10], features[10:20], features[20:])

    assert windows["train_start"] == "2026-01-01"
    assert windows["test_end"] == str(features["date"].iloc[-1])
    assert windows["val_rows"] == 10
