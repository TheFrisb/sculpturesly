from django.tasks import task

from mailer import services
from mailer.models import OutboundEmail


@task
def deliver_email_task(email_id: int) -> None:
    """Load the OutboundEmail and call deliver_email.

    Enqueue through enqueue_on_commit. A provider failure is stored on the email,
    not raised; OutboundEmail.DoesNotExist is stored on the TaskResult and logged
    by django.tasks with a note naming the email id.
    """
    try:
        services.deliver_email(email=OutboundEmail.objects.get(pk=email_id))
    except Exception as exc:
        exc.add_note(f"email_id={email_id}")
        raise
