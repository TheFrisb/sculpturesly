from typing import Any

from django.tasks import task

from analytics import services
from analytics.conversions import ConversionEvent
from orders.models import Order


@task
def capture_purchase_task(order_id: int) -> None:
    """Load the Order and call capture_purchase.

    Enqueue through enqueue_on_commit. A failure is stored on the TaskResult and
    logged by huey with a note naming the order id.
    """
    try:
        services.capture_purchase(order=Order.objects.get(pk=order_id))
    except Exception as exc:
        exc.add_note(f"order_id={order_id}")
        raise


@task
def report_purchase_task(order_id: int) -> None:
    """Load the Order and call report_purchase.

    Enqueue through enqueue_on_commit. A failure is stored on the TaskResult and
    logged by huey with a note naming the order id.
    """
    try:
        services.report_purchase(order=Order.objects.get(pk=order_id))
    except Exception as exc:
        exc.add_note(f"order_id={order_id}")
        raise


@task
def send_conversion_task(platform: str, event: dict[str, Any]) -> None:
    """Rebuild the ConversionEvent and call send_conversion.

    The event travels whole, as ConversionEvent.to_payload wrote it, because a
    page view or a cart change has no row to load. A failure is stored on the
    TaskResult and logged by huey with a note naming the platform and the event.
    """
    try:
        services.send_conversion(
            platform=platform, event=ConversionEvent.from_payload(event)
        )
    except Exception as exc:
        exc.add_note(f"platform={platform} event={event['name']} id={event['id']}")
        raise
