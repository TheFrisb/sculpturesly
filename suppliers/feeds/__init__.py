from functools import cache

from django.conf import settings
from django.utils.module_loading import import_string

from suppliers.exceptions import UnknownFeedParserError
from suppliers.feeds.base import FeedParser


@cache
def get_feed_parser(key: str) -> FeedParser:
    """Return the parser instance configured for key in settings.SUPPLIER_FEED_PARSERS.

    Use with a SupplierFeed.parser value; the result is cached, one instance per
    process and key, so parsers must be stateless.

    Raises:
        UnknownFeedParserError: when key is not configured.
        ImportError: when the configured dotted path cannot be imported.
    """
    try:
        path = settings.SUPPLIER_FEED_PARSERS[key]
    except KeyError:
        raise UnknownFeedParserError(key=key) from None
    return import_string(path)()
