from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from newsletter.services import (
    delete_stale_stock_alerts,
    delete_unconfirmed_subscribers,
)


@db_periodic_task(crontab(hour="4", minute="15"))
def delete_unconfirmed_subscribers_task() -> None:
    """Delete unconfirmed sign-ups and stale stock alerts every night at 04:15 UTC."""
    delete_unconfirmed_subscribers()
    delete_stale_stock_alerts()
