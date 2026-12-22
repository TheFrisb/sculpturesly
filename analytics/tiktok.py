from typing import Any

from django.conf import settings

from analytics.conversions import TIKTOK_NAMES, ConversionEvent
from common.http import OutboundError, post_json, read_json

API_URL = "https://business-api.tiktok.com/open_api/v1.3/event/track/"
INVALID_PARAMETERS = 40002
INVALID_TOKEN = 40105
REFUSAL_CODES = frozenset({INVALID_PARAMETERS, INVALID_TOKEN})


def send_event(*, event: ConversionEvent) -> None:
    """Send one website event to TikTok's Events API.

    TikTok deduplicates by event name and id, also against the browser's pixel. Does
    nothing while TIKTOK_PIXEL_ENABLED is off. With TIKTOK_TEST_EVENT_CODE set, the
    event shows in the Test events tool.

    Args:
        event: The event. Of its person, the hashed email, phone number and customer id
            are sent, and the IP address, user agent and TikTok's cookie values as they
            are.

    Raises:
        OutboundError: when TikTok cannot be reached or refuses the event;
            transient unless its code is in REFUSAL_CODES.
    """
    if not settings.TIKTOK_PIXEL_ENABLED:
        return
    person = event.person
    user = {
        "email": person.email,
        "phone": person.phone_plus,
        "external_id": person.external_id,
        "ttclid": person.ttclid,
        "ttp": person.ttp,
        "ip": person.ip,
        "user_agent": person.user_agent,
    }
    payload: dict[str, Any] = {
        "event_source": "web",
        "event_source_id": settings.TIKTOK_PIXEL_ID,
        "data": [
            {
                "event": TIKTOK_NAMES.get(event.name, event.name),
                "event_time": event.time,
                "event_id": event.id,
                "user": {key: value for key, value in user.items() if value},
                "page": {"url": event.url},
                "properties": _properties(event=event),
            }
        ],
    }
    if settings.TIKTOK_TEST_EVENT_CODE:
        payload["test_event_code"] = settings.TIKTOK_TEST_EVENT_CODE
    body = post_json(
        API_URL,
        payload=payload,
        service="TikTok",
        headers={"Access-Token": settings.TIKTOK_ACCESS_TOKEN},
    )
    answer = read_json(body, service="TikTok")
    if answer.get("code") != 0:
        raise OutboundError(
            f"TikTok refused the event: {answer.get('code')} {answer.get('message')}",
            is_transient=answer.get("code") not in REFUSAL_CODES,
        )


def _properties(*, event: ConversionEvent) -> dict[str, Any]:
    """Return the event's items, value and order id as TikTok's properties."""
    properties: dict[str, Any] = {}
    if event.items:
        properties["content_type"] = "product"
        properties["contents"] = [
            {
                "content_id": item.sku,
                "content_type": "product",
                "content_name": item.name,
                "price": float(item.price),
                "quantity": item.quantity,
            }
            for item in event.items
        ]
    if event.value is not None:
        properties["value"] = float(event.value)
        properties["currency"] = event.currency
    if event.order_id:
        properties["order_id"] = event.order_id
    return properties
