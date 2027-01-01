import json
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.http import HttpRequest, HttpResponsePermanentRedirect, QueryDict
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.utils.safestring import SafeString, mark_safe

SITE_NAME = "sculpturesly"
LANGUAGE = "en"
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


def breadcrumbs(*, crumbs: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Return a page's trail from the home page as a schema.org BreadcrumbList.

    Args:
        crumbs: Label and path of each page below the home page, the current one last.
    """
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": position,
                "name": label,
                "item": absolute_url(path),
            }
            for position, (label, path) in enumerate(
                [("Home", reverse("shop:home")), *crumbs], start=1
            )
        ],
    }


def website() -> dict[str, Any]:
    """Return the site's WebSite node by name and address, the same on every page."""
    return {
        "@type": "WebSite",
        "@id": absolute_url("/#website"),
        "name": SITE_NAME,
        "url": absolute_url(reverse("shop:home")),
        "inLanguage": LANGUAGE,
    }


def web_page(
    *, kind: str, name: str, path: str, description: str = "", **facts: Any
) -> dict[str, Any]:
    """Return a page of the site as a schema.org WebPage of a kind.

    Args:
        kind: WebPage or a type below it, such as CollectionPage or ContactPage.
        path: The page's canonical path.
        facts: Other properties, such as mainEntity.
    """
    url = absolute_url(path)
    return {
        "@type": kind,
        "@id": f"{url}#page",
        "url": url,
        "name": name,
        **({"description": description} if description else {}),
        "inLanguage": LANGUAGE,
        "isPartOf": website(),
        **facts,
    }


class SiteSitemap(Sitemap):
    """Sitemap whose URLs use the scheme and host of SITE_URL.

    The request's scheme is unreliable: it is http behind a TLS-terminating proxy.
    """

    protocol = urlsplit(settings.SITE_URL).scheme

    def get_domain(self, site: Any = None) -> str:
        return urlsplit(settings.SITE_URL).netloc


def moved_permanently(request: HttpRequest, url: str) -> HttpResponsePermanentRedirect:
    """Redirect permanently to url, keeping the request's query string.

    A filter that url sets gives way to the same one of the query string. Browsers ask
    again each time all the same, because an address can come back: one that kept both
    ways of a change that was taken back would go round in circles.
    """
    path, _, own = url.partition("?")
    query = QueryDict(own, mutable=True)
    for key, values in request.GET.lists():
        query.setlist(key, values)
    kept = query.urlencode()
    response = HttpResponsePermanentRedirect(f"{path}?{kept}" if kept else path)
    patch_cache_control(response, no_cache=True)
    return response
