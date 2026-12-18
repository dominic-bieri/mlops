import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import lightgbm as lgb
import pytest
from fake_data import make_features
from google.api_core.exceptions import NotFound

from sp500_vol.common import registry
from sp500_vol.common.registry import (
    CHAMPION,
    ModelRegistry,
    RegisteredModel,
    make_eval_metadata,
    make_labels,
    make_served_metadata,
)
from sp500_vol.common.schema import FEATURE_COLUMNS, LABEL_COLUMN

CREATED = datetime(2026, 11, 1, tzinfo=UTC)


def fake_registry(
    monkeypatch: pytest.MonkeyPatch,
    files: dict[str, str],
    alias: bool = True,
    labels: dict[str, str] | None = None,
) -> ModelRegistry:
    class FakeModel:
        resource_name = "models/1"
        version_id = "3"
        version_create_time = CREATED
        uri = "gs://bucket/run-1"

        def __init__(self, name: str) -> None:
            if not alias:
                raise NotFound(name)
            self.labels = {"run": "run-1"} if labels is None else labels

        @staticmethod
        def list(filter: str) -> list:
            return [FakeModel] if files else []

    def from_uri(uri: str, client: object) -> SimpleNamespace:
        file = uri.removeprefix(f"{FakeModel.uri}/")
        if file not in files:
            raise NotFound(uri)
        return SimpleNamespace(download_as_text=lambda: files[file])

    monkeypatch.setenv("GCP_PROJECT_ID", "project")
    monkeypatch.setenv("GCP_REGION", "region")
    monkeypatch.setattr(registry.aiplatform, "init", lambda **kwargs: None)
    monkeypatch.setattr(registry.aiplatform, "Model", FakeModel)
    monkeypatch.setattr(registry.storage, "Client", lambda project: SimpleNamespace(bucket=str))
    monkeypatch.setattr(registry.storage.Blob, "from_uri", from_uri)
    return ModelRegistry()


def model_text(columns: list[str] = FEATURE_COLUMNS, trees: int = 5) -> str:
    train = make_features(200, seed=1)
    renamed = train[FEATURE_COLUMNS].set_axis(columns, axis=1)
    model = lgb.LGBMRegressor(n_estimators=trees, verbose=-1).fit(renamed, train[LABEL_COLUMN])
    return model.booster_.model_to_string()


def test_load_returns_version_metadata_and_booster(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {
        "model.txt": model_text(trees=5),
        "eval_model.txt": model_text(trees=7),
        "metadata.json": json.dumps({"a": 1}),
    }

    champion = fake_registry(monkeypatch, files).load(CHAMPION)

    assert champion.version == "3"
    assert champion.labels == {"run": "run-1"}
    assert champion.created == CREATED
    assert champion.metadata == {"a": 1}
    assert champion.booster.feature_name() == FEATURE_COLUMNS
    assert champion.booster.num_trees() == 5


def test_champion_knows_its_training_days_and_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    metadata = {
        "train_end": "2026-12-10",
        "eval_train_end": "2025-12-01",
        "test_mae": {"model": 2.5, "har_rv": 2.8},
    }
    files = {"model.txt": model_text(), "metadata.json": json.dumps(metadata)}
    labels = {"run": "run-1", "snapshot": "features_1", "git_commit": "abc"}

    champion = fake_registry(monkeypatch, files, labels=labels).load(CHAMPION)

    assert champion.train_end == date(2026, 12, 10)
    assert champion.drift_reference_end == date(2025, 12, 1)
    assert champion.test_mae == {"model": 2.5, "har_rv": 2.8}
    assert champion.run == "run-1"
    assert champion.snapshot == "features_1"
    assert champion.git_commit == "abc"


def test_served_version_moves_train_end_and_keeps_eval_scores() -> None:
    eval_metadata = make_eval_metadata(date(2025, 12, 1), {"model": 2.5}, {}, {"vix_factor": 0.8})
    metadata = make_served_metadata(
        eval_metadata, date(2026, 12, 10), date(2026, 12, 17), {"vix_factor": 0.9}
    )
    labels = make_labels("run-1", "abc", "features_1")

    served = RegisteredModel("9", labels, CREATED, metadata, None)

    assert served.train_end == date(2026, 12, 10)
    assert served.data_end == date(2026, 12, 17)
    assert served.drift_reference_end == date(2025, 12, 1)
    assert served.test_mae == {"model": 2.5}
    assert served.metadata["vix_factor"] == 0.9
    assert (served.run, served.git_commit, served.snapshot) == ("run-1", "abc", "features_1")


def test_older_version_ends_drift_reference_and_data_at_train_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = {"model.txt": model_text(), "metadata.json": json.dumps({"train_end": "2025-12-01"})}

    champion = fake_registry(monkeypatch, files).load(CHAMPION)

    assert champion.drift_reference_end == date(2025, 12, 1)
    assert champion.data_end == date(2025, 12, 1)


def test_load_for_gate_returns_eval_model(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {
        "model.txt": model_text(trees=5),
        "eval_model.txt": model_text(trees=7),
        "metadata.json": "{}",
    }

    champion = fake_registry(monkeypatch, files).load(CHAMPION, eval_model=True)

    assert champion.booster.num_trees() == 7


def test_load_for_gate_without_eval_model_returns_model(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"model.txt": model_text(trees=5), "metadata.json": "{}"}

    champion = fake_registry(monkeypatch, files).load(CHAMPION, eval_model=True)

    assert champion.booster.num_trees() == 5


def test_no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fake_registry(monkeypatch, {}).load(CHAMPION) is None


def test_no_champion_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"model.txt": model_text(), "metadata.json": "{}"}

    assert fake_registry(monkeypatch, files, alias=False).load(CHAMPION) is None


def test_model_without_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"model.txt": model_text()}

    assert fake_registry(monkeypatch, files).load(CHAMPION) is None


def test_model_with_other_features(monkeypatch: pytest.MonkeyPatch) -> None:
    other = [f"old_{column}" for column in FEATURE_COLUMNS]
    files = {"model.txt": model_text(other), "metadata.json": "{}"}

    assert fake_registry(monkeypatch, files).load(CHAMPION) is None


def test_used_snapshots_come_from_version_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    labels = {"1": {"snapshot": "features_a"}, "2": {}, "3": {"snapshot": "features_b"}}

    class FakeVersion:
        resource_name = "models/1"

        def __init__(self, name: str) -> None:
            self.labels = labels[name.split("@")[1]]

        @staticmethod
        def list(filter: str) -> list:
            return [FakeVersion]

    class FakeModelRegistry:
        def __init__(self, model: str) -> None:
            pass

        def list_versions(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(version_id=version) for version in labels]

    model_registry = fake_registry(monkeypatch, {})
    monkeypatch.setattr(registry.aiplatform, "Model", FakeVersion)
    monkeypatch.setattr(registry.aiplatform.models, "ModelRegistry", FakeModelRegistry)

    assert model_registry.get_used_snapshots() == {"features_a", "features_b"}
