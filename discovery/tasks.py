from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from discovery import services


@db_periodic_task(crontab(hour="5", minute="15"))
def count_pages_task() -> None:
    """Call count_pages every night at 05:15 UTC."""
    services.count_pages()
