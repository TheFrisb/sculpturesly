from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from cart import services


@db_periodic_task(crontab(hour="4", minute="30"))
def delete_stale_guest_carts_task() -> None:
    """Call delete_stale_guest_carts every night at 04:30 UTC."""
    services.delete_stale_guest_carts()
