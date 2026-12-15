from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from accounts.services import delete_unconfirmed_users


@db_periodic_task(crontab(hour="4", minute="20"))
def delete_unconfirmed_users_task() -> None:
    """Call delete_unconfirmed_users every night at 04:20 UTC."""
    delete_unconfirmed_users()
