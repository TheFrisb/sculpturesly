from django.conf import settings
from django.http import HttpRequest

from analytics.pixels import split_url

ORIGINS = {
    "/product/": "piece",
    "/category/": "list",
    "/collection/": "list",
    "/collections/": "list",
    "/search/": "search",
    "/blog/": "journal",
}


def read_origin(request: HttpRequest) -> str:
    """Return the kind of page in the shop that a reader came from.

    That is piece, list, search, journal or other, and empty for a reader who came from
    outside. What was searched for is not read.
    """
    before = split_url(request.headers.get("Referer", ""))
    if before.netloc != split_url(settings.SITE_URL).netloc:
        return ""
    found = (kind for start, kind in ORIGINS.items() if before.path.startswith(start))
    return next(found, "other")
