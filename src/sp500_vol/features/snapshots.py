import logging
from datetime import date

from sp500_vol.common.bigquery import BigQueryClient
from sp500_vol.common.registry import ModelRegistry
from sp500_vol.common.schema import get_snapshot_date

logger = logging.getLogger(__name__)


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
        if age.days > 90:
            to_delete.append(name)
    return to_delete


def delete_old_snapshots(bq: BigQueryClient, registry: ModelRegistry, today: date) -> list[str]:
    snapshots = bq.get_snapshots()
    used = registry.get_used_snapshots()
    to_delete = get_snapshots_to_delete(snapshots, used, today)
    for name in to_delete:
        bq.delete_snapshot(name)
        logger.info("deleted snapshot %s", name)
    return to_delete
