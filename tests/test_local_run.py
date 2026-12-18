from contextlib import nullcontext
from datetime import date
from pathlib import Path

import lightgbm as lgb
import pandas as pd
import pytest
from fake_data import FakeRegistry, make_features

from sp500_vol.inference import batch
from sp500_vol.training import train


class FakeBigQuery:
    def __init__(self, features: pd.DataFrame) -> None:
        self.features = features
        self.written_tables = []

    def get_latest_snapshot(self, prefix: str) -> str:
        return "features_test"

    def read_table(self, table: str) -> pd.DataFrame:
        return self.features

    def get_dates(self, table: str) -> set[date]:
        return set()

    def append(self, df: pd.DataFrame, table: str) -> None:
        self.written_tables.append(table)


class FakeTracker:
    def __init__(self) -> None:
        self.run_name = ""
        self.params: dict = {}

    def init(self, **kwargs: object) -> None:
        pass

    def start_run(self, run_name: str) -> nullcontext:
        self.run_name = run_name
        return nullcontext()

    def log_params(self, params: dict) -> None:
        self.params.update(params)

    def log_metrics(self, metrics: dict) -> None:
        pass


def run_training_with_test_mae(
    monkeypatch: pytest.MonkeyPatch, summary: Path, test_mae: float
) -> tuple[FakeRegistry, FakeTracker]:
    features = make_features(2000, seed=1, start="2018-01-01")
    result = train.train_and_evaluate(features, "features_test")
    result.metadata["test_mae"]["model"] = test_mae
    registry = FakeRegistry(features)
    tracker = FakeTracker()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(train, "ModelRegistry", lambda: registry)
    monkeypatch.setattr(train, "aiplatform", tracker)

    train.track_and_register(result)

    return registry, tracker


def test_rejected_candidate_is_stored_and_nothing_registered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    summary = tmp_path / "summary.md"

    registry, tracker = run_training_with_test_mae(monkeypatch, summary, 99.0)

    candidate_uri = f"gs://models/{tracker.run_name}"
    assert list(registry.files[tracker.run_name]) == ["eval_model.txt"]
    assert registry.registered == []
    assert tracker.params["candidate_uri"] == candidate_uri
    assert tracker.params["model_version"] == "none"
    assert f"Candidate: {candidate_uri}" in summary.read_text()


def test_passing_candidate_is_stored_and_registered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry, tracker = run_training_with_test_mae(monkeypatch, tmp_path / "summary.md", 0.0)

    folder = registry.files[tracker.run_name]
    eval_booster = lgb.Booster(model_str=folder["eval_model.txt"])
    served_booster = lgb.Booster(model_str=folder["model.txt"])
    assert registry.registered == [tracker.run_name]
    assert tracker.params["model_version"] == "4"
    assert served_booster.num_trees() == eval_booster.num_trees()
    assert folder["model.txt"] != folder["eval_model.txt"]


def test_local_training_tracks_and_registers_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    bq = FakeBigQuery(make_features(2000, seed=1, start="2018-01-01"))
    tracked = []
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(train, "BigQueryClient", lambda: bq)
    monkeypatch.setattr(train, "track_and_register", tracked.append)

    train.main()

    assert tracked == []


def test_local_inference_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    features = make_features(500, seed=1)
    bq = FakeBigQuery(features)
    registry = FakeRegistry(features)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(batch, "BigQueryClient", lambda: bq)
    monkeypatch.setattr(batch, "ModelRegistry", lambda: registry)

    batch.main()

    assert bq.written_tables == []


def test_inference_in_github_actions_writes_predictions_and_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    features = make_features(500, seed=1)
    bq = FakeBigQuery(features)
    registry = FakeRegistry(features)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(batch, "BigQueryClient", lambda: bq)
    monkeypatch.setattr(batch, "ModelRegistry", lambda: registry)

    batch.main()

    assert bq.written_tables == ["predictions", "drift"]
