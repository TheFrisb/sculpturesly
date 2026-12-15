import json
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.http import HttpRequest, HttpResponsePermanentRedirect
from django.utils.safestring import SafeString, mark_safe

SITE_NAME = "sculpturesly"
JSON_ESCAPES = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}


def absolute_url(path: str) -> str:
    """Return the full address of a path on the site."""
    return f"{settings.SITE_URL}{path}"


def structured_data(data: dict[str, Any]) -> SafeString:
    """Return schema.org data as JSON, safe inside a script tag.

    Args:
        data: The data without its @context; must be JSON-serializable.
    """
    document = {"@context": "https://schema.org", **data}
    return mark_safe(json.dumps(document).translate(JSON_ESCAPES))


class SiteSitemap(Sitemap):
    """A sitemap whose addresses start with SITE_URL, as the canonical links do.

    Without it the addresses follow the request, which is plain http behind a
    proxy that ends TLS.
    """

    protocol = urlsplit(settings.SITE_URL).scheme

    def get_domain(self, site: Any = None) -> str:
        return urlsplit(settings.SITE_URL).netloc


def moved_permanently(request: HttpRequest, path: str) -> HttpResponsePermanentRedirect:
    """Redirect permanently to path, keeping the request's query string.

    Args:
        request: The request for the old address.
        path: Path of the new address.
    """
    query = request.GET.urlencode()
    return HttpResponsePermanentRedirect(f"{path}?{query}" if query else path)
