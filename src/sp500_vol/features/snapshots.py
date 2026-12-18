import logging
from datetime import date, datetime

from sp500_vol.common.bigquery import BigQueryClient
from sp500_vol.common.registry import ModelRegistry
from sp500_vol.common.schema import SNAPSHOT_PREFIX, SNAPSHOT_TIME_FORMAT

logger = logging.getLogger(__name__)

MAX_SNAPSHOT_AGE_DAYS = 90


def get_snapshot_date(name: str) -> date:
    timestamp = name.removeprefix(SNAPSHOT_PREFIX)
    return datetime.strptime(timestamp, SNAPSHOT_TIME_FORMAT).date()


# older features can be built again from the append-only raw tables (ADR 1)
def get_snapshots_to_delete(snapshots: list[str], used: set[str], today: date) -> list[str]:
    if not snapshots:
        return []
    newest = max(snapshots)
    to_delete = []
    for name in sorted(snapshots):
        if name == newest or name in used:
            continue
        age = today - get_snapshot_date(name)
        if age.days > MAX_SNAPSHOT_AGE_DAYS:
            to_delete.append(name)
    return to_delete


def delete_old_snapshots(bq: BigQueryClient, today: date) -> list[str]:
    snapshots = bq.get_snapshots(SNAPSHOT_PREFIX)
    used = ModelRegistry().get_used_snapshots()
    to_delete = get_snapshots_to_delete(snapshots, used, today)
    for name in to_delete:
        bq.delete_snapshot(name)
        logger.info("deleted snapshot %s", name)
    return to_delete
