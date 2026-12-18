from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
from fake_data import make_data

from sp500_vol.common.schema import FEATURE_COLUMNS, HORIZON, LABEL_COLUMN
from sp500_vol.features import build, validate
from sp500_vol.features.build import (
    RV_WINDOWS,
    VIX_CHANGE_DAYS,
    build_features,
    build_spy_features,
    daily_variance,
)


def test_features_do_not_look_into_the_future() -> None:
    sp500, vix = make_data()
    cut = 80

    changed_sp500 = sp500.copy()
    prices = ["open", "high", "low", "close"]
    changed_sp500.loc[cut + 1 :, prices] = changed_sp500.loc[cut + 1 :, prices] * 1.5
    changed_vix = vix.copy()
    changed_vix.loc[cut + 1 :, "close"] = 80.0

    before = build_features(sp500, vix)
    after = build_features(changed_sp500, changed_vix)

    cut_date = sp500.loc[cut, "date"]
    before_row = before[before["date"] == cut_date]
    after_row = after[after["date"] == cut_date]

    assert before_row[FEATURE_COLUMNS].equals(after_row[FEATURE_COLUMNS])
    assert before_row[LABEL_COLUMN].iloc[0] != after_row[LABEL_COLUMN].iloc[0]


def test_label_is_realized_vol_of_next_five_days() -> None:
    sp500, _ = make_data()

    df = build_spy_features(sp500)

    assert df.loc[50, LABEL_COLUMN] == pytest.approx(df.loc[55, "rv_5d"])


def test_last_five_days_have_no_label() -> None:
    sp500, vix = make_data()

    df = build_features(sp500, vix)

    labels = df[LABEL_COLUMN]
    assert labels.tail(HORIZON).isna().all()
    assert labels.iloc[:-HORIZON].notna().all()


def test_first_days_without_full_window_are_dropped() -> None:
    sp500, vix = make_data()

    df = build_features(sp500, vix)

    assert df["date"].iloc[0] == sp500.loc[max(RV_WINDOWS), "date"]


def test_dividend_drop_is_not_a_return() -> None:
    sp500 = pd.DataFrame(
        {
            "date": pd.bdate_range("2024-03-14", periods=2).date,
            "open": [510.0, 508.5],
            "high": [510.0, 508.5],
            "low": [510.0, 508.5],
            "close": [510.0, 508.5],
            "div_cash": [0.0, 1.5],
        }
    )

    df = build_spy_features(sp500)

    assert df.loc[1, "log_return"] == pytest.approx(0.0)
    assert daily_variance(sp500).iloc[1] == pytest.approx(0.0)


def test_without_intraday_move_variance_is_squared_return() -> None:
    sp500, _ = make_data()
    for column in ["open", "high", "low"]:
        sp500[column] = sp500["close"]

    df = build_spy_features(sp500)

    assert daily_variance(sp500).iloc[1:].to_numpy() == pytest.approx(
        (df["log_return"] ** 2).iloc[1:].to_numpy()
    )


def test_vix_on_a_market_holiday_does_not_shorten_the_change() -> None:
    sp500, vix = make_data()
    holiday = pd.DataFrame({"date": [pd.Timestamp("2024-03-30").date()], "close": [99.0]})
    vix_with_holiday = pd.concat([vix, holiday]).sort_values("date")

    df = build_features(sp500, vix_with_holiday).set_index("date")

    expected = build_features(sp500, vix).set_index("date")
    assert df["vix_change_5d"].equals(expected["vix_change_5d"])
    first_day = df.index[0]
    five_days_before = sp500.loc[sp500["date"] < first_day, "date"].iloc[-VIX_CHANGE_DAYS]
    vix_by_day = vix.set_index("date")["close"]
    assert df.loc[first_day, "vix_change_5d"] == pytest.approx(
        vix_by_day[first_day] - vix_by_day[five_days_before]
    )


def test_missing_vix_day_drops_that_day_and_the_day_five_later() -> None:
    sp500, vix = make_data()
    missing = sp500.loc[70, "date"]

    df = build_features(sp500, vix[vix["date"] != missing])

    dates = set(df["date"])
    assert missing not in dates
    assert sp500.loc[70 + VIX_CHANGE_DAYS, "date"] not in dates
    assert sp500.loc[71, "date"] in dates


class FakeBigQuery:
    def __init__(self) -> None:
        self.sp500, self.vix = make_data()
        self.written_tables = []
        self.snapshots = ["features_20240101_210000"]

    def read_table(self, table: str) -> pd.DataFrame:
        return self.sp500 if table == "sp500" else self.vix

    def replace_all(self, df: pd.DataFrame, table: str) -> None:
        self.written_tables.append(table)

    def create_snapshot(self, table: str, snapshot: str, description: str) -> None:
        self.snapshots.append(snapshot)

    def get_snapshots(self, prefix: str) -> list[str]:
        return self.snapshots

    def delete_snapshot(self, snapshot: str) -> None:
        self.snapshots.remove(snapshot)


class FakeRegistry:
    def get_used_snapshots(self) -> set[str]:
        return set()


def test_local_build_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    bq = FakeBigQuery()
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    build.update_feature_store(bq, FakeRegistry(), ONE_DAY_BEHIND)

    assert bq.written_tables == []


ONE_DAY_BEHIND = datetime(2024, 5, 22, 21, 0, tzinfo=UTC)
TWO_DAYS_BEHIND = datetime(2024, 5, 23, 21, 0, tzinfo=UTC)


@pytest.fixture
def github_run_summary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    monkeypatch.setattr(validate, "MIN_FEATURE_ROWS", 10)
    return path


def test_stale_run_writes_nothing(github_run_summary: Path) -> None:
    bq = FakeBigQuery()

    with pytest.raises(ValueError, match="2 trading day"):
        build.update_feature_store(bq, FakeRegistry(), TWO_DAYS_BEHIND)

    assert bq.written_tables == []
    assert bq.snapshots == ["features_20240101_210000"]
    assert not github_run_summary.exists()


def test_run_one_day_behind_writes_and_warns(
    github_run_summary: Path, capsys: pytest.CaptureFixture
) -> None:
    bq = FakeBigQuery()

    build.update_feature_store(bq, FakeRegistry(), ONE_DAY_BEHIND)

    assert bq.written_tables == ["features"]
    assert bq.snapshots == ["features_20240522_210000"]
    assert capsys.readouterr().out.startswith("::warning title=Features: not fresh::")
    text = github_run_summary.read_text()
    assert "Snapshot: features_20240522_210000" in text
    assert "Rows: 40" in text
    assert "Newest day: 2024-05-20" in text
    assert "Deleted snapshots: features_20240101_210000" in text
