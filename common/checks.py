from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error


def check_turnstile_keys(**kwargs: Any) -> list[CheckMessage]:
    """Return an error when only one of the two Turnstile keys is set."""
    if bool(settings.TURNSTILE_SITE_KEY) != bool(settings.TURNSTILE_SECRET_KEY):
        return [
            Error(
                "Only one of TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY is set.",
                hint="Set both to check that forms are posted by a person, or "
                "empty both to turn the check off.",
                id="common.E001",
            )
        ]
    return []
