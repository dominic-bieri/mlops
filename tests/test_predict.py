from datetime import UTC, date, datetime

import numpy as np
from fake_data import FakeRegistry, make_features
from sklearn.linear_model import LinearRegression

from sp500_vol.common.baselines import FORECASTS, HAR_COLUMNS, get_baselines, get_forecasts
from sp500_vol.common.registry import RegisteredModel
from sp500_vol.common.schema import LABEL_COLUMN
from sp500_vol.inference.batch import get_backfill, get_new_days
from sp500_vol.training.model import refit_model
from sp500_vol.training.train import refit_and_register, train_and_evaluate


def test_forecasts_with_saved_baselines_match_training() -> None:
    train = make_features(500, seed=1)
    test = make_features(50, seed=2)
    booster = refit_model(train, trees=30).booster_

    df = get_forecasts(test, booster, get_baselines(train))

    har = LinearRegression().fit(train[HAR_COLUMNS], train[LABEL_COLUMN])
    assert list(df.columns) == FORECASTS
    assert np.allclose(df["har_rv"], har.predict(test[HAR_COLUMNS]))
    assert np.allclose(df["rv_20d"], test["rv_20d"])


def test_metadata_has_baselines_and_train_end_of_served_model() -> None:
    features = make_features(2000, seed=1, start="2018-01-01")
    features.loc[features.index[-5:], LABEL_COLUMN] = None

    result = train_and_evaluate(features, "features_test")
    registry = FakeRegistry(features)
    registry.store_candidate(result.eval_model, result.metadata, "run-1")

    refit_and_register(registry, result, "run-1")

    served = registry.files["run-1"]["metadata.json"]
    evaluated = registry.files["run-1"]["eval_metadata.json"]
    assert set(served["har_coef"]) == set(HAR_COLUMNS)
    assert served["train_end"] == str(features["date"].iloc[-6])
    assert served["data_end"] == str(features["date"].iloc[-1])
    assert served["eval_train_end"] == evaluated["train_end"]
    assert served["har_intercept"] != evaluated["har_intercept"]
    assert set(served["test_mae"]) == {"model", "rv_20d", "har_rv", "vix_scaled"}


def make_champion(train_end: date, data_end: date | None = None) -> RegisteredModel:
    metadata = {"train_end": str(train_end)}
    if data_end is not None:
        metadata["data_end"] = str(data_end)
    return RegisteredModel("9", {}, datetime(2026, 12, 18, tzinfo=UTC), metadata, None)


def test_first_run_fills_test_period_as_backfill() -> None:
    features = make_features(30, seed=1)
    champion = make_champion(features["date"].iloc[19], features["date"].iloc[29])

    new_days = get_new_days(features, set(), champion)
    backfill = get_backfill(new_days["date"], set())

    assert new_days["date"].tolist() == features["date"].iloc[20:].tolist()
    assert backfill.tolist() == [True] * 9 + [False]


def test_new_champion_skips_days_its_training_data_covers() -> None:
    features = make_features(30, seed=1)
    done = set(features["date"].iloc[:22])
    champion = make_champion(features["date"].iloc[19], features["date"].iloc[25])

    new_days = get_new_days(features, done, champion)

    assert new_days["date"].tolist() == features["date"].iloc[26:].tolist()


def test_catches_up_missed_days_as_live() -> None:
    features = make_features(30, seed=1)
    done = set(features["date"].iloc[:27])
    champion = make_champion(features["date"].iloc[10], features["date"].iloc[15])

    new_days = get_new_days(features, done, champion)
    backfill = get_backfill(new_days["date"], done)

    assert new_days["date"].tolist() == features["date"].iloc[27:].tolist()
    assert not backfill.any()


def test_older_version_fills_test_period_before_first_live_forecast() -> None:
    features = make_features(30, seed=1)
    done = {features["date"].iloc[25]}

    new_days = get_new_days(features, done, make_champion(features["date"].iloc[19]))
    backfill = get_backfill(new_days["date"], done).tolist()

    assert len(new_days) == 9
    assert backfill == [True] * 5 + [False] * 4


def test_champion_trained_on_the_newest_day_has_nothing_new() -> None:
    features = make_features(30, seed=1)
    newest = features["date"].iloc[-1]
    champion = make_champion(features["date"].iloc[19], newest)

    new_days = get_new_days(features, {features["date"].iloc[25]}, champion)

    assert new_days.empty
    assert "date" in new_days.columns


def test_nothing_new_twice() -> None:
    features = make_features(30, seed=1)
    champion = make_champion(features["date"].iloc[0])

    assert get_new_days(features, set(features["date"]), champion).empty
