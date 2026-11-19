from django.tasks import task

from payments import services
from payments.models import Payment, WebhookEvent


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


@task
def refund_payment_task(payment_id: int) -> None:
    """Load the Payment and call refund_payment.

    Enqueue through enqueue_on_commit. A refund the provider could not take is
    tried again by sync_due_payments.
    """
    try:
        services.refund_payment(payment=Payment.objects.get(pk=payment_id))
    except Exception as exc:
        exc.add_note(f"payment_id={payment_id}")
        raise


@task
def sync_due_payments_task() -> None:
    """Call sync_due_payments; enqueue it on a schedule, such as every hour."""
    services.sync_due_payments()
