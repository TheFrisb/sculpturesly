from functools import cache

from django.conf import settings
from django.utils.module_loading import import_string

from ai.providers.base import TextProvider, UpscaleProvider


@cache
def get_upscale_provider() -> UpscaleProvider:
    """Return the provider instance configured in settings.UPSCALE_PROVIDER.

    Raises:
        ImportError: when the configured dotted path cannot be imported.
    """
    return import_string(settings.UPSCALE_PROVIDER)()


@cache
def get_text_provider() -> TextProvider:
    """Return the provider instance configured in settings.TEXT_PROVIDER.

    Raises:
        ImportError: when the configured dotted path cannot be imported.
    """
    return import_string(settings.TEXT_PROVIDER)()
