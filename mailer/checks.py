from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error

POSTMARK_PROVIDER = "mailer.providers.postmark.PostmarkProvider"


def check_postmark_token(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with Postmark as the email provider and no server token."""
    if settings.EMAIL_PROVIDER == POSTMARK_PROVIDER and not (
        settings.POSTMARK_SERVER_TOKEN
    ):
        return [
            Error(
                "EMAIL_PROVIDER is Postmark but POSTMARK_SERVER_TOKEN is empty.",
                hint="Set POSTMARK_SERVER_TOKEN, or pick another EMAIL_PROVIDER.",
                id="mailer.E001",
            )
        ]
    return []
