import logging
from decimal import Decimal
from typing import Any
from urllib.error import HTTPError

from django.tasks import Task, task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from analytics import services
from analytics.conversions import ConversionEvent
from common.tasks import enqueue_retry
from orders.models import Order

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 8
TOO_MANY_REQUESTS = 429
SERVER_ERROR = 500


@task
def capture_purchase_task(order_id: int, attempt: int = 1) -> None:
    """Load the Order and call capture_purchase, trying again if PostHog fails.

    Enqueue through enqueue_on_commit. An unreachable PostHog is tried again with
    a growing wait, up to MAX_ATTEMPTS. Any other failure is stored on the
    TaskResult and logged by huey with a note naming the order id.
    """
    try:
        services.capture_purchase(order=Order.objects.get(pk=order_id))
    except OSError as exc:
        _retry(capture_purchase_task, exc=exc, attempt=attempt, order_id=order_id)
    except Exception as exc:
        exc.add_note(f"order_id={order_id}")
        raise


@task
def capture_order_placed_task(order_id: int, attempt: int = 1) -> None:
    """Load the Order and call capture_order_placed, trying again if PostHog fails.

    Enqueue through enqueue_on_commit. An unreachable PostHog is tried again with
    a growing wait, up to MAX_ATTEMPTS. Any other failure is stored on the
    TaskResult and logged by huey with a note naming the order id.
    """
    try:
        services.capture_order_placed(order=Order.objects.get(pk=order_id))
    except OSError as exc:
        _retry(capture_order_placed_task, exc=exc, attempt=attempt, order_id=order_id)
    except Exception as exc:
        exc.add_note(f"order_id={order_id}")
        raise


@task
def report_purchase_task(order_id: int, platform: str, attempt: int = 1) -> None:
    """Load the Order and call report_purchase for one platform, trying again.

    Enqueue through enqueue_on_commit. An unreachable platform is tried again with
    a growing wait, up to MAX_ATTEMPTS. Any other failure is stored on the
    TaskResult and logged by huey with a note naming the order and platform.
    """
    try:
        services.report_purchase(
            order=Order.objects.get(pk=order_id), platform=platform
        )
    except OSError as exc:
        _retry(
            report_purchase_task,
            exc=exc,
            attempt=attempt,
            order_id=order_id,
            platform=platform,
        )
    except Exception as exc:
        exc.add_note(f"order_id={order_id} platform={platform}")
        raise


@task
def capture_refund_task(
    order_id: int, amount: str, total_refunded: str, attempt: int = 1
) -> None:
    """Load the Order and call capture_refund with the amounts as Decimals.

    Enqueue through enqueue_on_commit. An unreachable PostHog is tried again with
    a growing wait, up to MAX_ATTEMPTS. Any other failure is stored on the
    TaskResult and logged by huey with a note naming the order id.
    """
    try:
        services.capture_refund(
            order=Order.objects.get(pk=order_id),
            amount=Decimal(amount),
            total_refunded=Decimal(total_refunded),
        )
    except OSError as exc:
        _retry(
            capture_refund_task,
            exc=exc,
            attempt=attempt,
            order_id=order_id,
            amount=amount,
            total_refunded=total_refunded,
        )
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


@db_periodic_task(crontab(minute="40"))
def report_due_purchases_task() -> None:
    """Call report_due_purchases every hour at :40."""
    services.report_due_purchases()


def _retry(task_: Task, *, exc: OSError, attempt: int, **kwargs: Any) -> None:
    """Queue task_ again with a growing wait, or log it as dropped.

    A refusal other than a rate limit or a server error is not tried again, also
    when an adapter wrapped it in its own message.
    """
    answer = exc if isinstance(exc, HTTPError) else exc.__cause__
    is_refused = (
        isinstance(answer, HTTPError)
        and answer.code < SERVER_ERROR
        and answer.code != TOO_MANY_REQUESTS
    )
    ids = " ".join(f"{key}={value}" for key, value in kwargs.items() if key != "amount")
    if not is_refused and enqueue_retry(
        task_, attempt=attempt, max_attempts=MAX_ATTEMPTS, **kwargs
    ):
        logger.warning(
            "%s failed on attempt %s (%s), tried again: %s",
            task_.name,
            attempt,
            ids,
            exc,
        )
        return
    logger.error("%s dropped on attempt %s (%s): %s", task_.name, attempt, ids, exc)
