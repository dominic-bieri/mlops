from datetime import date

import pytest

from sp500_vol.features import build
from sp500_vol.features.snapshots import get_snapshots_to_delete

TODAY = date(2026, 12, 18)
NEWEST = "features_20261218_150000"


def test_snapshot_89_days_old_is_kept() -> None:
    snapshots = ["features_20260920_150000", NEWEST]

    assert get_snapshots_to_delete(snapshots, set(), TODAY) == []


def test_snapshot_91_days_old_is_deleted() -> None:
    snapshots = ["features_20260918_150000", NEWEST]

    assert get_snapshots_to_delete(snapshots, set(), TODAY) == ["features_20260918_150000"]


def test_snapshot_of_a_model_version_is_kept_at_any_age() -> None:
    snapshots = ["features_20250101_150000", NEWEST]

    used = {"features_20250101_150000"}

    assert get_snapshots_to_delete(snapshots, used, TODAY) == []


def test_newest_snapshot_is_kept_at_any_age() -> None:
    snapshots = ["features_20250101_150000", "features_20250102_150000"]

    assert get_snapshots_to_delete(snapshots, set(), TODAY) == ["features_20250101_150000"]


def test_snapshot_without_time_in_its_name_is_kept() -> None:
    snapshots = ["features_20261201", "features_20260918_150000", NEWEST]

    assert get_snapshots_to_delete(snapshots, set(), TODAY) == ["features_20260918_150000"]


def test_no_snapshots_nothing_to_delete() -> None:
    assert get_snapshots_to_delete([], set(), TODAY) == []


def test_failed_cleanup_only_warns(capsys: pytest.CaptureFixture) -> None:
    def no_registry() -> None:
        raise PermissionError("no access to the registry")

    deleted = build.clean_up_snapshots(None, no_registry, TODAY)

    assert deleted == []
    out = capsys.readouterr().out
    assert out.startswith("::warning title=Features: snapshot cleanup failed::PermissionError")
