import json
from enum import StrEnum
from typing import Any

from django.conf import settings
from django.http import HttpResponse

from common.htmx import add_trigger

CAPTURE_TRIGGER = "analytics:capture"


class Event(StrEnum):
    """Every custom event the shop reports to PostHog."""

    CART_ITEM_ADDED = "cart_item_added"
    CART_ITEM_REMOVED = "cart_item_removed"
    DISCOUNT_APPLIED = "discount_applied"
    NEWSLETTER_SUBSCRIBED = "newsletter_subscribed"
    CONTACT_MESSAGE_SENT = "contact_message_sent"
    ACCOUNT_CREATED = "account_created"
    PURCHASE_COMPLETED = "purchase_completed"
    ORDER_REFUNDED = "order_refunded"


def track(response: HttpResponse, event: Event, **properties: Any) -> None:
    """Have the visitor's browser report event to PostHog when it gets response.

    The event rides on the response as an htmx trigger, so the browser's PostHog
    library sends it under the visitor's own consent choice. Nothing is added
    while POSTHOG_ENABLED is off.

    Args:
        response: Response to an htmx request.
        event: The event to report.
        **properties: Event properties; must be JSON-serializable and hold no
            personal data.
    """
    if not settings.POSTHOG_ENABLED:
        return
    triggers = json.loads(response.get("HX-Trigger", "{}"))
    events = triggers.get(CAPTURE_TRIGGER, {}).get("events", [])
    events.append({"name": event, "properties": properties})
    add_trigger(response, CAPTURE_TRIGGER, {"events": events})
