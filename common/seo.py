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
    """Return the absolute URL of a path on the site."""
    return f"{settings.SITE_URL}{path}"


def structured_data(data: dict[str, Any]) -> SafeString:
    """Return schema.org data as JSON, escaped for use inside a script tag.

    Args:
        data: JSON-serializable data without its @context, which is added.
    """
    document = {"@context": "https://schema.org", **data}
    return mark_safe(json.dumps(document).translate(JSON_ESCAPES))


class SiteSitemap(Sitemap):
    """Sitemap whose URLs use the scheme and host of SITE_URL.

    The request's scheme is unreliable: it is http behind a TLS-terminating proxy.
    """

    protocol = urlsplit(settings.SITE_URL).scheme

    def get_domain(self, site: Any = None) -> str:
        return urlsplit(settings.SITE_URL).netloc


def moved_permanently(request: HttpRequest, path: str) -> HttpResponsePermanentRedirect:
    """Redirect permanently to path, keeping the request's query string."""
    query = request.GET.urlencode()
    return HttpResponsePermanentRedirect(f"{path}?{query}" if query else path)
