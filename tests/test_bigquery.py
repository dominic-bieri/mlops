from types import SimpleNamespace

import pytest

from sp500_vol.common import bigquery


def fake_client(monkeypatch: pytest.MonkeyPatch, names: list[str]) -> bigquery.BigQueryClient:
    tables = [SimpleNamespace(table_type="SNAPSHOT", table_id=name) for name in names]
    tables.append(SimpleNamespace(table_type="TABLE", table_id="features"))
    client = SimpleNamespace(list_tables=lambda dataset: tables)
    monkeypatch.setenv("GCP_PROJECT_ID", "project")
    monkeypatch.setenv("BQ_DATASET", "dataset")
    monkeypatch.setattr(bigquery.bigquery, "Client", lambda project: client)
    return bigquery.BigQueryClient()


def test_only_snapshots_of_the_feature_pipeline_count(monkeypatch: pytest.MonkeyPatch) -> None:
    names = [
        "features_20261201_150000",
        "features_backup",
        "features_20261218",
        "features_20261218_150000",
    ]

    bq = fake_client(monkeypatch, names)

    assert bq.get_snapshots() == ["features_20261201_150000", "features_20261218_150000"]
    assert bq.get_latest_snapshot() == "features_20261218_150000"


def test_no_snapshot_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    bq = fake_client(monkeypatch, ["features_backup"])

    with pytest.raises(ValueError, match="run the feature pipeline first"):
        bq.get_latest_snapshot()
