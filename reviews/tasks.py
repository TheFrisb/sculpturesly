from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from reviews.services import send_due_review_invites


@db_periodic_task(crontab(hour="9", minute="30"))
def send_due_review_invites_task() -> None:
    """Call send_due_review_invites every morning at 09:30 UTC."""
    send_due_review_invites()
