from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error

POSTMARK_PROVIDER = "mailer.providers.postmark.PostmarkProvider"
DJANGO_MAIL_PROVIDER = "mailer.providers.django_mail.DjangoMailProvider"
DEV_BACKENDS = (
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
)


def check_postmark_token(**kwargs: Any) -> list[CheckMessage]:
    """Return an error when Postmark is the email provider without a server token."""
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


def check_email_backend(**kwargs: Any) -> list[CheckMessage]:
    """Return an error when a development email backend is used outside DEBUG."""
    is_django_mail = settings.EMAIL_PROVIDER == DJANGO_MAIL_PROVIDER
    if not settings.DEBUG and is_django_mail and settings.EMAIL_BACKEND in DEV_BACKENDS:
        return [
            Error(
                "Emails would not be sent: EMAIL_BACKEND is a development backend.",
                hint="Set EMAIL_PROVIDER to Postmark, or an EMAIL_BACKEND that sends.",
                id="mailer.E002",
            )
        ]
    return []
