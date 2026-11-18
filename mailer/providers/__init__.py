from functools import cache

from django.conf import settings
from django.utils.module_loading import import_string

from mailer.providers.base import EmailProvider


@cache
def get_email_provider() -> EmailProvider:
    """Return the provider instance configured in settings.EMAIL_PROVIDER.

    Use in deliver_email; the result is cached, one instance per process, so
    providers must be stateless.

    Raises:
        ImportError: when the configured dotted path cannot be imported.
    """
    return import_string(settings.EMAIL_PROVIDER)()
