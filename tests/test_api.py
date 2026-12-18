from collections.abc import Iterator
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest
from fake_data import make_features
from fastapi.testclient import TestClient

from sp500_vol.common.registry import RegisteredModel
from sp500_vol.inference import api
from sp500_vol.training.model import refit_model


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    metadata = {
        "train_end": "2001-12-31",
        "test_mae": {"model": 2.5, "rv_20d": 3.0, "har_rv": 2.8, "vix_scaled": 3.1},
    }
    labels = {"run": "run-1", "snapshot": "features_1", "git_commit": "abc"}
    booster = refit_model(make_features(50, seed=1), trees=1).booster_
    created = datetime(2002, 1, 1, tzinfo=UTC)
    registered = RegisteredModel("3", labels, created, metadata, booster)

    dates = pd.bdate_range("2000-01-03", periods=10).date
    predictions = pd.DataFrame(
        {
            "date": dates,
            "model": 15.0,
            "rv_20d": 14.0,
            "har_rv": 16.0,
            "vix_scaled": 17.0,
            "vix": 20.0,
            "horizon_days": 5,
            "model_version": "3",
            "predicted_at": pd.Timestamp("2000-01-15 15:00", tz="UTC"),
            "actual": [15.5] * 5 + [np.nan] * 5,
            "backfill": [None, True] + [False] * 8,
        }
    )
    # rv_5d drifted earlier, only vix in the newest run
    drift = pd.DataFrame(
        {
            "date": [dates[-2], dates[-1], dates[-1]],
            "feature": ["rv_5d", "rv_5d", "vix"],
            "psi": [0.4, 0.1, 0.3],
            "threshold": 0.2,
            "model_version": "3",
        }
    )

    monkeypatch.setattr(api, "get_model", lambda version: registered)
    monkeypatch.setattr(api, "read_predictions", lambda: predictions)
    monkeypatch.setattr(api, "read_drift", lambda: drift)
    monkeypatch.setenv("GITHUB_SHA", "def")
    with TestClient(api.app) as test_client:
        yield test_client


def test_open_predictions_have_no_actual(client: TestClient) -> None:
    rows = client.get("/predictions").json()

    assert len(rows) == 10
    assert rows[0]["actual"] == 15.5
    assert rows[0]["backfill"] is False
    assert rows[1]["backfill"] is True
    assert rows[-1]["actual"] is None
    assert rows[-1]["vix"] == 20.0
    assert rows[-1]["predicted_at"] == "2000-01-15T15:00:00Z"


def test_model_shows_test_and_live_mae(client: TestClient) -> None:
    body = client.get("/model").json()

    assert body["run"] == "run-1"
    assert body["test_mae"]["model"] == 2.5
    assert body["live_days"] == 4
    assert body["live_forecasts"] == 9
    assert body["live_since"] == "2000-01-03"
    assert body["live_mae"]["model"] == 0.5
    assert body["live_mae"]["vix_scaled"] == 1.5
    assert body["drifted"] == ["vix"]
    assert body["api_commit"] == "def"
    # fake features are from 2000
    assert body["stale"] is True


@pytest.mark.parametrize(
    ("newest", "today", "expected"),
    [
        (date(2026, 11, 13), date(2026, 11, 16), False),
        (date(2026, 11, 13), date(2026, 11, 18), False),
        (date(2026, 11, 13), date(2026, 11, 19), True),
    ],
    ids=["after weekend", "after Monday holiday", "missing day"],
)
def test_stale(newest: date, today: date, expected: bool) -> None:
    assert api.is_stale(newest, today) == expected


def live_error_client(
    monkeypatch: pytest.MonkeyPatch, versions: list[str], days: int = 30
) -> TestClient:
    dates = pd.bdate_range("2026-10-01", periods=30).date
    realised = 20.0
    model_error = [100.0] * 3 + list(range(25)) + [0.0] * 2
    predictions = pd.DataFrame(
        {
            "date": dates,
            "model": [realised + error for error in model_error],
            "har_rv": [realised + 100.0] * 3 + [realised + 2.0] * 27,
            "actual": [realised] * 28 + [np.nan] * 2,
            "backfill": [True] * 3 + [False] * 27,
            "model_version": ["7"] * 3 + versions + ["9"] * 2,
        }
    )
    monkeypatch.setattr(api, "read_predictions", lambda: predictions.head(days))
    return TestClient(api.app)


def test_live_error_is_the_mean_of_all_known_live_forecasts_so_far(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = live_error_client(monkeypatch, ["8"] * 12 + ["9"] * 13)

    rows = client.get("/live-error").json()

    assert len(rows) == 25
    assert rows[0]["date"] == "2026-10-06"
    model = [row["model"] for row in rows]
    assert model[:4] == [0.0, 0.5, 1.0, 1.5]
    assert model[-1] == 12.0
    assert [row["har_rv"] for row in rows] == [2.0] * 25


def test_live_error_marks_version_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    client = live_error_client(monkeypatch, ["8"] * 21 + ["9"] * 4)

    rows = client.get("/live-error").json()

    new_version = [row["new_version"] for row in rows]
    assert new_version == [False] * 21 + [True] + [False] * 3
    assert rows[21]["model_version"] == "9"


def test_live_error_is_empty_without_known_live_forecasts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = live_error_client(monkeypatch, ["8"] * 25, days=3)

    assert client.get("/live-error").json() == []


def test_runs_show_test_mae_and_registered_version(monkeypatch: pytest.MonkeyPatch) -> None:
    experiments = pd.DataFrame(
        {
            "run_name": ["run-20261024-143741", "run-20261201-170056"],
            "param.snapshot": ["features_20261024_140040", "features_20261201_150130"],
            "param.trees": [101.0, 102.0],
            "param.model_version": ["1", "none"],
            "metric.test_mae": [2.88, np.nan],
            "metric.model_test_mae": [np.nan, 3.33],
            "metric.har_rv_test_mae": [3.28, 3.75],
            "metric.rv_20d_test_mae": [3.67, 4.25],
            "metric.vix_scaled_test_mae": [3.37, 3.82],
            "metric.current_test_mae": [np.nan, 3.326],
        }
    )
    monkeypatch.setattr(api, "read_runs", lambda: experiments)

    rows = TestClient(api.app).get("/runs").json()

    assert [row["run"] for row in rows] == ["run-20261201-170056", "run-20261024-143741"]
    assert rows[0]["model"] == 3.33
    assert rows[0]["champion"] == 3.326
    assert rows[0]["version"] is None
    assert rows[1]["model"] == 2.88
    assert rows[1]["champion"] is None
    assert rows[1]["version"] == "1"
    assert rows[1]["trees"] == 101
