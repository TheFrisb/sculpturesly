from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from quotes import services


@db_periodic_task(crontab(hour="6", minute="0", day_of_week="1-5"))
def follow_up_requests_task() -> None:
    """Call follow_up_requests on working days at 06:00 UTC."""
    services.follow_up_requests()


@db_periodic_task(crontab(hour="7", minute="0"))
def remind_buyers_task() -> None:
    """Call remind_buyers daily at 07:00 UTC."""
    services.remind_buyers()


@db_periodic_task(crontab(hour="4", minute="45"))
def delete_ended_quotes_task() -> None:
    """Call delete_ended_quotes daily at 04:45 UTC."""
    services.delete_ended_quotes()
