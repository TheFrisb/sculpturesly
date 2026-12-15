import json
from enum import StrEnum
from typing import Any

from django.conf import settings
from django.http import HttpResponse

from catalog.models import ProductVariant
from common.htmx import add_trigger

CAPTURE_TRIGGER = "analytics:capture"


class Event(StrEnum):
    """Custom events reported to PostHog."""

    PRODUCT_VIEWED = "product_viewed"
    CART_ITEM_ADDED = "cart_item_added"
    CART_ITEM_REMOVED = "cart_item_removed"
    DISCOUNT_APPLIED = "discount_applied"
    DISCOUNT_REFUSED = "discount_refused"
    CHECKOUT_STARTED = "checkout_started"
    CHECKOUT_FAILED = "checkout_failed"
    ORDER_PLACED = "order_placed"
    NEWSLETTER_SUBSCRIBED = "newsletter_subscribed"
    STOCK_ALERT_REQUESTED = "stock_alert_requested"
    CONTACT_MESSAGE_SENT = "contact_message_sent"
    ACCOUNT_CREATED = "account_created"
    PURCHASE_COMPLETED = "purchase_completed"
    ORDER_REFUNDED = "order_refunded"


def track(response: HttpResponse, event: Event, **properties: Any) -> None:
    """Add event to the response as an htmx trigger for the browser to report.

    The browser's PostHog library sends it, subject to the visitor's consent. Does
    nothing while POSTHOG_ENABLED is off.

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


def page_events(event: Event, **properties: Any) -> list[dict[str, Any]]:
    """Return event in the form the analytics_events context variable takes.

    The browser's PostHog library sends it after the page loads, subject to the
    visitor's consent.

    Args:
        event: The event to report.
        **properties: Event properties; must be JSON-serializable and hold no
            personal data.

    Returns:
        A one-item list, or an empty list while POSTHOG_ENABLED is off.
    """
    if not settings.POSTHOG_ENABLED:
        return []
    return [{"name": event, "properties": properties}]


def piece_properties(variant: ProductVariant) -> dict[str, Any]:
    """Return a variant's SKU, product name, price and currency for an event."""
    return {
        "sku": variant.sku,
        "name": variant.product.name,
        "price": float(variant.price),
        "currency": settings.STORE_CURRENCY,
    }
