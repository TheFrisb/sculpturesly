from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from newsletter.services import delete_unconfirmed_subscribers


@db_periodic_task(crontab(hour="4", minute="15"))
def delete_unconfirmed_subscribers_task() -> None:
    """Call delete_unconfirmed_subscribers every night at 04:15 UTC."""
    delete_unconfirmed_subscribers()
