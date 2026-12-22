from functools import cache

from django.conf import settings
from django.utils.module_loading import import_string

from payments.providers.base import PaymentProvider


@cache
def get_payment_provider() -> PaymentProvider:
    """Return the provider instance configured in settings.PAYMENT_PROVIDER.

    Raises:
        ImportError: when the configured dotted path cannot be imported.
        ImproperlyConfigured: when the provider lacks a setting it needs, or is a
            development provider and DEBUG is off.
    """
    return import_string(settings.PAYMENT_PROVIDER)()
