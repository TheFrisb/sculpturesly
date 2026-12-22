from typing import Any

from django.conf import settings

from analytics.conversions import ConversionEvent
from common.http import post_json

API_URL = "https://graph.facebook.com/v27.0"


def send_event(*, event: ConversionEvent) -> None:
    """Send one website event to Meta's Conversions API.

    Meta deduplicates by event name and id, also against the browser's pixel. Does
    nothing while META_PIXEL_ENABLED is off. With META_TEST_EVENT_CODE set, the event
    also shows in the Test events tool.

    Args:
        event: The event. Its person's contact details are hashes; the IP address, user
            agent and cookie values are sent as they are.

    Raises:
        OutboundError: when Meta cannot be reached or refuses the event.
    """
    if not settings.META_PIXEL_ENABLED:
        return
    person = event.person
    user_data = {
        "em": person.email,
        "ph": person.phone,
        "fn": person.first_name,
        "ln": person.last_name,
        "ct": person.city,
        "zp": person.postal_code,
        "country": person.country,
        "external_id": person.external_id,
        "client_ip_address": person.ip,
        "client_user_agent": person.user_agent,
        "fbp": person.fbp,
        "fbc": person.fbc,
    }
    payload: dict[str, Any] = {
        "data": [
            {
                "event_name": event.name,
                "event_time": event.time,
                "event_id": event.id,
                "event_source_url": event.url,
                "action_source": "website",
                "user_data": {key: value for key, value in user_data.items() if value},
                "custom_data": _custom_data(event=event),
            }
        ],
        "access_token": settings.META_ACCESS_TOKEN,
    }
    if settings.META_TEST_EVENT_CODE:
        payload["test_event_code"] = settings.META_TEST_EVENT_CODE
    post_json(
        f"{API_URL}/{settings.META_PIXEL_ID}/events", payload=payload, service="Meta"
    )


def _custom_data(*, event: ConversionEvent) -> dict[str, Any]:
    """Return the event's items, value and order id as Meta's custom_data."""
    data: dict[str, Any] = {}
    if event.items:
        data["content_type"] = "product"
        data["content_ids"] = [item.sku for item in event.items]
        data["contents"] = [
            {
                "id": item.sku,
                "quantity": item.quantity,
                "item_price": float(item.price),
            }
            for item in event.items
        ]
        data["num_items"] = sum(item.quantity for item in event.items)
    if event.value is not None:
        data["value"] = float(event.value)
        data["currency"] = event.currency
    if event.order_id:
        data["order_id"] = event.order_id
    return data
