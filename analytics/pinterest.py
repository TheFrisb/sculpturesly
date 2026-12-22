from typing import Any

from django.conf import settings

from analytics.conversions import PINTEREST_NAMES, ConversionEvent
from common.http import OutboundError, post_json, read_json

API_URL = "https://api.pinterest.com/v5"


def send_event(*, event: ConversionEvent) -> None:
    """Send one website event to Pinterest's Conversions API.

    Pinterest deduplicates by event name and id, also against the browser's tag. Does
    nothing while PINTEREST_TAG_ENABLED is off.

    Args:
        event: The event. Its person's contact details are hashes; the IP address, user
            agent and click id are sent as they are.

    Raises:
        OutboundError: when Pinterest cannot be reached or refuses the event.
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
    body = post_json(
        f"{API_URL}/ad_accounts/{settings.PINTEREST_AD_ACCOUNT_ID}/events",
        payload=payload,
        service="Pinterest",
        headers={"Authorization": f"Bearer {settings.PINTEREST_ACCESS_TOKEN}"},
    )
    answer = read_json(body, service="Pinterest")
    failed = [
        result.get("error_message")
        for result in answer.get("events", [])
        if result.get("status") != "processed"
    ]
    if failed:
        raise OutboundError(
            f"Pinterest refused the event: {failed[0]}", is_transient=False
        )


def _custom_data(*, event: ConversionEvent) -> dict[str, Any]:
    """Return the event's items, value and order id as Pinterest's custom_data."""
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
