import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from django.conf import settings

from analytics.conversions import PINTEREST_NAMES, ConversionEvent

API_URL = "https://api.pinterest.com/v5"
TIMEOUT_SECONDS = 10
REFUSAL_LENGTH = 500


def send_event(*, event: ConversionEvent) -> None:
    """Send one website event to Pinterest's Conversions API.

    Pinterest counts an event once when the browser's tag reports the same name
    and id, so sending one again is harmless. Nothing is sent while
    PINTEREST_TAG_ENABLED is off.

    Args:
        event: The event; its person holds hashes, never the details themselves.

    Raises:
        OSError: when Pinterest cannot be reached or refuses the event.
    """
    if not settings.PINTEREST_TAG_ENABLED:
        return
    person = event.person
    hashed = {
        "em": person.email,
        "ph": person.phone,
        "fn": person.first_name,
        "ln": person.last_name,
        "ct": person.city,
        "zp": person.postal_code,
        "country": person.country,
        "external_id": person.external_id,
    }
    user_data: dict[str, Any] = {key: [value] for key, value in hashed.items() if value}
    browser = {
        "client_ip_address": person.ip,
        "client_user_agent": person.user_agent,
        "click_id": person.epik,
    }
    user_data |= {key: value for key, value in browser.items() if value}
    payload = {
        "data": [
            {
                "event_name": PINTEREST_NAMES[event.name],
                "action_source": "web",
                "event_time": event.time,
                "event_id": event.id,
                "event_source_url": event.url,
                "partner_name": "direct",
                "user_data": user_data,
                "custom_data": _custom_data(event=event),
            }
        ]
    }
    request = Request(
        f"{API_URL}/ad_accounts/{settings.PINTEREST_AD_ACCOUNT_ID}/events",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {settings.PINTEREST_ACCESS_TOKEN}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            answer = json.loads(response.read())
    except HTTPError as exc:
        refusal = exc.read().decode(errors="replace")[:REFUSAL_LENGTH]
        raise OSError(f"Pinterest refused the event: {exc.code} {refusal}") from exc
    failed = [
        result.get("error_message")
        for result in answer.get("events", [])
        if result.get("status") != "processed"
    ]
    if failed:
        raise OSError(f"Pinterest refused the event: {failed[0]}")


def _custom_data(*, event: ConversionEvent) -> dict[str, Any]:
    """Describe what the event is about: its pieces, value or order."""
    data: dict[str, Any] = {}
    if event.items:
        data["content_ids"] = [item.sku for item in event.items]
        data["contents"] = [
            {"id": item.sku, "item_price": str(item.price), "quantity": item.quantity}
            for item in event.items
        ]
        data["num_items"] = sum(item.quantity for item in event.items)
    if event.value is not None:
        data["value"] = str(event.value)
        data["currency"] = event.currency
    if event.order_id:
        data["order_id"] = event.order_id
    return data
