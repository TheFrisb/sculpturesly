from datetime import datetime
from typing import Any
from uuid import UUID

from django.conf import settings

from common.http import post_json


def send_event(
    *,
    event: str,
    distinct_id: str,
    properties: dict[str, Any],
    timestamp: datetime,
    uuid: UUID,
) -> None:
    """Send one event to PostHog's capture API; nothing while POSTHOG_ENABLED is off.

    PostHog keeps one copy of events that share uuid, event, distinct_id and
    timestamp, so sending the same event again is harmless.

    Args:
        event: Name of the event.
        distinct_id: PostHog id of the visitor the event belongs to.
        properties: Event properties; must be JSON-serializable.
        timestamp: When the event happened.
        uuid: Identity of the event.

    Raises:
        OutboundError: when PostHog cannot be reached or refuses the event.
    """
    if not settings.POSTHOG_ENABLED:
        return
    payload = {
        "api_key": settings.POSTHOG_PROJECT_TOKEN,
        "event": event,
        "distinct_id": distinct_id,
        "properties": properties,
        "timestamp": timestamp.isoformat(),
        "uuid": str(uuid),
    }
    post_json(f"{settings.POSTHOG_HOST}/i/v0/e/", payload=payload, service="PostHog")
