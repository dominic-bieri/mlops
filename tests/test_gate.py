from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from fake_data import make_features
from sklearn.metrics import mean_absolute_error

from sp500_vol.common.registry import RegisteredModel
from sp500_vol.common.schema import FEATURE_COLUMNS, LABEL_COLUMN
from sp500_vol.training.gate import MAX_CHAMPION_AGE, check_gate, get_test_mae
from sp500_vol.training.model import refit_model
from sp500_vol.training.train import get_windows

NOW = datetime(2026, 12, 1, tzinfo=UTC)
TEST_MAE = {"model": 2.88, "har_rv": 3.28}
STRESSED = {"model": 4.00, "har_rv": 4.50}


@pytest.mark.parametrize(
    ("test_mae", "stressed_mae", "expected"),
    [
        (TEST_MAE, STRESSED, []),
        ({"model": 3.30, "har_rv": 3.28}, STRESSED, ["test MAE not below HAR-RV"]),
        ({"model": 3.28, "har_rv": 3.28}, STRESSED, ["test MAE not below HAR-RV"]),
        (TEST_MAE, {"model": 4.60, "har_rv": 4.50}, ["stressed MAE above HAR-RV"]),
        (TEST_MAE, {"model": 4.50, "har_rv": 4.50}, []),
        (TEST_MAE, {}, []),
    ],
    ids=[
        "all pass",
        "loses to HAR",
        "tie with HAR",
        "loses to HAR on stressed days",
        "tie with HAR on stressed days",
        "no stressed test day",
    ],
)
def test_gate_without_champion(test_mae: dict, stressed_mae: dict, expected: list[str]) -> None:
    decision = check_gate(test_mae, stressed_mae, None, make_features(10, seed=1), NOW)

    assert decision.failed == expected
    assert decision.champion_mae is None


def make_champion(age: timedelta) -> RegisteredModel:
    booster = refit_model(make_features(500, seed=1), trees=30).booster_
    return RegisteredModel("3", {}, NOW - age, {}, booster)


def mae_on(champion: RegisteredModel, test: pd.DataFrame) -> float:
    return mean_absolute_error(test[LABEL_COLUMN], champion.booster.predict(test[FEATURE_COLUMNS]))


def test_champion_is_scored_on_the_same_test_window() -> None:
    champion = make_champion(timedelta(days=30))
    test = make_features(200, seed=2)

    decision = check_gate(TEST_MAE, STRESSED, champion, test, NOW)

    assert decision.champion_mae == pytest.approx(mae_on(champion, test))


@pytest.mark.parametrize(
    ("factor", "expected"),
    [(1.0, []), (1.02, []), (1.021, ["test MAE more than 2 % above champion"])],
    ids=["same as champion", "2 % above champion", "2.1 % above champion"],
)
def test_candidate_may_be_2_percent_above_champion(factor: float, expected: list[str]) -> None:
    champion = make_champion(timedelta(days=30))
    test = make_features(200, seed=2)
    model_mae = mae_on(champion, test) * factor
    test_mae = {"model": model_mae, "har_rv": model_mae + 1}

    decision = check_gate(test_mae, STRESSED, champion, test, NOW)

    assert decision.failed == expected


def test_old_champion_does_not_count() -> None:
    champion = make_champion(MAX_CHAMPION_AGE + timedelta(days=1))
    test = make_features(200, seed=2)
    model_mae = mae_on(champion, test) * 2
    test_mae = {"model": model_mae, "har_rv": model_mae + 1}

    decision = check_gate(test_mae, STRESSED, champion, test, NOW)

    assert decision.failed == []
    assert decision.champion_mae is None


def test_stressed_days_have_vix_above_20() -> None:
    test = pd.DataFrame({"vix": [12.0, 20.0, 25.0, 35.0]})
    errors = pd.DataFrame({"model": [1.0, 2.0, 3.0, 5.0], "har_rv": [2.0, 2.0, 4.0, 6.0]})

    test_mae, stressed_mae = get_test_mae(test, errors)

    assert test_mae == {"model": 2.75, "har_rv": 3.5}
    assert stressed_mae == {"model": 4.0, "har_rv": 5.0}


def test_no_stressed_test_day_gives_no_stressed_mae() -> None:
    test = pd.DataFrame({"vix": [12.0, 15.0]})
    errors = pd.DataFrame({"model": [1.0, 2.0], "har_rv": [2.0, 2.0]})

    _, stressed_mae = get_test_mae(test, errors)

    assert stressed_mae == {}


def test_windows_name_dates_and_rows() -> None:
    features = make_features(30, seed=1, start="2026-01-01")

    windows = get_windows(features[:10], features[10:20], features[20:])

    assert windows["train_start"] == "2026-01-01"
    assert windows["test_end"] == str(features["date"].iloc[-1])
    assert windows["val_rows"] == 10
