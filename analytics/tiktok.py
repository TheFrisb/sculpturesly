import json
from typing import Any
from urllib.request import Request, urlopen

from django.conf import settings

from analytics.conversions import TIKTOK_NAMES, ConversionEvent

API_URL = "https://business-api.tiktok.com/open_api/v1.3/event/track/"
TIMEOUT_SECONDS = 10


def send_event(*, event: ConversionEvent) -> None:
    """Send one website event to TikTok's Events API.

    TikTok counts an event once when the browser's pixel reports the same name
    and id, so sending one again is harmless. Of the customer's details only the
    email, the phone number and the shop's own id are sent. While
    TIKTOK_TEST_EVENT_CODE is set the event shows in the Test events tool.
    Nothing is sent while TIKTOK_PIXEL_ENABLED is off.

    Args:
        event: The event; its person holds hashes, never the details themselves.

    Raises:
        OSError: when TikTok cannot be reached or refuses the event.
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
    request = Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Access-Token": settings.TIKTOK_ACCESS_TOKEN,
            "Content-Type": "application/json",
        },
    )
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        answer = json.loads(response.read())
    if answer.get("code") != 0:
        raise OSError(
            f"TikTok refused the event: {answer.get('code')} {answer.get('message')}"
        )


def _properties(*, event: ConversionEvent) -> dict[str, Any]:
    """Describe what the event is about: its pieces, value, search or order."""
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
    if event.search:
        properties["search_string"] = event.search
    if event.order_id:
        properties["order_id"] = event.order_id
    return properties
