import logging

from django.tasks import task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from mailer import services
from mailer.models import OutboundEmail

logger = logging.getLogger(__name__)


@task
def deliver_email_task(email_id: int) -> None:
    """Load the OutboundEmail, call deliver_email, and queue it again if due.

    Enqueue through enqueue_on_commit. A provider failure is stored on the email,
    not raised; one that may pass is queued again for the email's retry_at. An
    email deleted with its account is skipped. Any other failure is stored on the
    TaskResult and logged by huey with a note naming the email id.
    """
    email = OutboundEmail.objects.filter(pk=email_id).first()
    if email is None:
        logger.info("Email %s not sent: it was deleted", email_id)
        return
    try:
        email = services.deliver_email(email=email)
    except Exception as exc:
        exc.add_note(f"email_id={email_id}")
        raise
    if email.retry_at is not None:
        deliver_email_task.using(run_after=email.retry_at).enqueue(email_id=email.pk)


@db_periodic_task(crontab(hour="5", minute="0"))
def erase_old_email_bodies_task() -> None:
    """Call erase_old_email_bodies every night at 05:00 UTC."""
    services.erase_old_email_bodies()


@db_periodic_task(crontab(minute="*/10"))
def redeliver_due_emails_task() -> None:
    """Call redeliver_due_emails every 10 minutes."""
    services.redeliver_due_emails()
