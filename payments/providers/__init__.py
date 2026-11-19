from functools import cache

from django.conf import settings
from django.utils.module_loading import import_string

from payments.providers.base import PaymentProvider


@cache
def get_payment_provider() -> PaymentProvider:
    """Return the provider instance configured in settings.PAYMENT_PROVIDER.

    Use in payments.services and the webhook view; the result is cached, one
    instance per process, so providers must keep no state between calls.

    Raises:
        ImportError: when the configured dotted path cannot be imported.
    """
    return import_string(settings.PAYMENT_PROVIDER)()
