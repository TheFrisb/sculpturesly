from pathlib import Path

from django.tasks import task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from suppliers.models import SupplierFeed
from suppliers.services import import_feed, remind_stale_feeds, send_due_stock_alerts


@task
def import_supplier_feed_task(feed_id: int, path: str, force: bool = False) -> None:
    """Load the SupplierFeed, call import_feed on the file at path and delete the file.

    Arguments must be JSON-serializable, so path is a string. The import records
    its own failure on its run row; errors, including SupplierFeed.DoesNotExist,
    are stored on the TaskResult, not raised, and logged by huey with a
    note naming the feed id and path.
    """
    file = Path(path)
    try:
        with file.open("rb") as source:
            import_feed(
                feed=SupplierFeed.objects.get(pk=feed_id), source=source, force=force
            )
    except Exception as exc:
        exc.add_note(f"feed_id={feed_id} path={path}")
        raise
    finally:
        file.unlink(missing_ok=True)


@db_periodic_task(crontab(hour="6", minute="5"))
def remind_stale_feeds_task() -> None:
    """Call remind_stale_feeds every morning at 06:05 UTC, after the daily summary."""
    remind_stale_feeds()


@db_periodic_task(crontab(minute="*/15"))
def send_due_stock_alerts_task() -> None:
    """Call send_due_stock_alerts every 15 minutes."""
    send_due_stock_alerts()
