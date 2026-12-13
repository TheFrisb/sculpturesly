from django.tasks import task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from payments import services
from payments.models import WebhookEvent


@task
def process_webhook_event_task(webhook_event_id: int) -> None:
    """Load the WebhookEvent and call process_webhook_event.

    Enqueue through enqueue_on_commit. A failure is stored on the event by the
    service and on the TaskResult, with a note naming the event id.
    """
    try:
        services.process_webhook_event(
            event=WebhookEvent.objects.get(pk=webhook_event_id)
        )
    except Exception as exc:
        exc.add_note(f"webhook_event_id={webhook_event_id}")
        raise


@db_periodic_task(crontab(minute="0,15,30,45"))
def sync_due_payments_task() -> None:
    """Call sync_due_payments every 15 minutes, before cancel_stale_orders_task."""
    services.sync_due_payments()


@db_periodic_task(crontab(minute="10,25,40,55"))
def requeue_lost_webhooks_task() -> None:
    """Call requeue_lost_webhooks every 15 minutes."""
    services.requeue_lost_webhooks()


@db_periodic_task(crontab(hour="4", minute="45"))
def strip_old_webhook_payloads_task() -> None:
    """Call strip_old_webhook_payloads every night at 04:45 UTC."""
    services.strip_old_webhook_payloads()
