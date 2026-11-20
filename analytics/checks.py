from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error


def check_posthog_token(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with PostHog switched on and no project token to send to."""
    if settings.POSTHOG_ENABLED and not settings.POSTHOG_PROJECT_TOKEN:
        return [
            Error(
                "POSTHOG_ENABLED is on but POSTHOG_PROJECT_TOKEN is empty.",
                hint="Set POSTHOG_PROJECT_TOKEN, or turn POSTHOG_ENABLED off.",
                id="analytics.E001",
            )
        ]
    return []
