from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import CheckMessage, Error

TOKEN_MIN_LENGTH = 32
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def check_transfer_settings(**kwargs: Any) -> list[CheckMessage]:
    """Refuse to start with a guessable token or a remote reached over plain HTTP."""
    errors: list[CheckMessage] = []
    for name in ("TRANSFER_TOKEN", "TRANSFER_REMOTE_TOKEN"):
        if 0 < len(getattr(settings, name)) < TOKEN_MIN_LENGTH:
            errors.append(
                Error(
                    f"{name} is shorter than {TOKEN_MIN_LENGTH} characters.",
                    hint="Make one with: python -c "
                    '"import secrets; print(secrets.token_urlsafe(48))"',
                    id="transfer.E001",
                )
            )
    url = urlsplit(settings.TRANSFER_REMOTE_URL)
    if settings.TRANSFER_REMOTE_URL and not (
        url.scheme == "https" or (url.scheme == "http" and url.hostname in LOCAL_HOSTS)
    ):
        errors.append(
            Error(
                "TRANSFER_REMOTE_URL must start with https://.",
                hint="Plain http is allowed for localhost only; the token travels "
                "with every request.",
                id="transfer.E002",
            )
        )
    return errors
