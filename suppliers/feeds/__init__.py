from functools import cache

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.module_loading import import_string

from suppliers.feeds.base import FeedParser


@cache
def get_feed_parser(key: str) -> FeedParser:
    """Return the parser instance configured for key in settings.SUPPLIER_FEED_PARSERS.

    Use with a SupplierFeed.parser value; the result is cached, one instance per
    process and key, so parsers must be stateless.

    Raises:
        ValidationError: unknown_parser when key is not configured.
        ImportError: when the configured dotted path cannot be imported.
    """
    try:
        path = settings.SUPPLIER_FEED_PARSERS[key]
    except KeyError:
        raise ValidationError(
            "Unknown feed parser %(key)s.", code="unknown_parser", params={"key": key}
        ) from None
    return import_string(path)()
