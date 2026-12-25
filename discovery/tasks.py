from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from discovery import services


@db_periodic_task(crontab(hour="5", minute="15"))
def count_pages_task() -> None:
    """Call count_pages every night at 05:15 UTC."""
    services.count_pages()


@db_periodic_task(crontab(hour="5", minute="30"))
def keep_journal_task() -> None:
    """Every night at 05:30 UTC, once the pages are counted, look after the Journal.

    Its stories are checked, and pieces are cut out for the rows in them and for the
    ends of its pages.
    """
    services.check_stories()
    services.prepare_rows()
    services.prepare_crowds()
