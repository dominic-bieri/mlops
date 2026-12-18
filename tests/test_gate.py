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
    get_champion_mae,
    get_failed_conditions,
    get_windows,
)

TEST_MAE = {"model": 2.88, "har_rv": 3.28}
STRESSED = {"model": 4.00, "har_rv": 4.50}


@pytest.mark.parametrize(
    ("test_mae", "stressed_mae", "champion_mae", "expected"),
    [
        (TEST_MAE, STRESSED, None, []),
        ({"model": 3.30, "har_rv": 3.28}, STRESSED, None, ["test MAE not below HAR-RV"]),
        ({"model": 3.28, "har_rv": 3.28}, STRESSED, None, ["test MAE not below HAR-RV"]),
        (TEST_MAE, {"model": 4.60, "har_rv": 4.50}, None, ["stressed MAE above HAR-RV"]),
        (TEST_MAE, {"model": 4.50, "har_rv": 4.50}, None, []),
        (TEST_MAE, {}, None, []),
        ({"model": 1.02, "har_rv": 3.28}, STRESSED, 1.00, []),
        (
            {"model": 1.021, "har_rv": 3.28},
            STRESSED,
            1.00,
            ["test MAE more than 2 % above champion"],
        ),
        ({"model": 3.30, "har_rv": 3.25}, STRESSED, 3.50, ["test MAE not below HAR-RV"]),
    ],
    ids=[
        "no champion, all pass",
        "loses to HAR",
        "tie with HAR",
        "loses to HAR on stressed days",
        "tie with HAR on stressed days",
        "no stressed test day",
        "2 % above champion",
        "2.1 % above champion",
        "beats champion, loses to HAR",
    ],
)
def test_failed_conditions(
    test_mae: dict, stressed_mae: dict, champion_mae: float | None, expected: list[str]
) -> None:
    failed = get_failed_conditions(test_mae, stressed_mae, champion_mae)

    assert failed == expected


def make_champion(booster: lgb.Booster, age: timedelta) -> RegisteredModel:
    return RegisteredModel("3", {}, datetime.now(UTC) - age, {}, booster)


def test_champion_mae_on_new_test() -> None:
    model = refit_model(make_features(500, seed=1), trees=30)
    test = make_features(200, seed=2)

    champion_mae = get_champion_mae(make_champion(model.booster_, timedelta(days=30)), test)

    expected = mean_absolute_error(test[LABEL_COLUMN], model.predict(test[FEATURE_COLUMNS]))
    assert champion_mae == pytest.approx(expected)


def test_no_champion() -> None:
    assert get_champion_mae(None, make_features(10, seed=1)) is None


def test_old_champion_does_not_count() -> None:
    model = refit_model(make_features(500, seed=1), trees=30)
    champion = make_champion(model.booster_, MAX_MODEL_AGE + timedelta(days=1))

    assert get_champion_mae(champion, make_features(200, seed=2)) is None


def test_windows_name_dates_and_rows() -> None:
    features = make_features(30, seed=1, start="2026-01-01")

    windows = get_windows(features[:10], features[10:20], features[20:])

    assert windows["train_start"] == "2026-01-01"
    assert windows["test_end"] == str(features["date"].iloc[-1])
    assert windows["val_rows"] == 10
