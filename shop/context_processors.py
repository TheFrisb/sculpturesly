from django.conf import settings
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from cart.models import Cart
from cart.selectors import get_cart_summary
from cart.session import get_request_cart
from catalog.models import Category
from common.seo import absolute_url
from content.models import PopularSearch

POPULAR_SEARCH_LIMIT = 5


def categories(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the active top-level categories to every template as categories.

    The list is lazy and loaded once, so the header menu, the search panel, the
    footer and the page share one query, and a page that reads none runs none.
    """
    return {
        "categories": SimpleLazyObject(
            lambda: list(Category.objects.filter(parent=None, is_active=True))
        )
    }


def cart_summary(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the visitor's CartSummary to every template as cart_summary.

    The summary is lazy, so a page that never reads it runs no query, and a view
    that passes its own cart_summary replaces it. A request refused before its
    user was read, as one for a host the shop does not serve is, gets an empty
    summary.
    """
    return {
        "cart_summary": SimpleLazyObject(
            lambda: get_cart_summary(cart=_visitor_cart(request))
        )
    }


def _visitor_cart(request: HttpRequest) -> Cart | None:
    """Return the visitor's cart; None for a request refused before auth ran."""
    if not hasattr(request, "user"):
        return None
    return get_request_cart(request)


def popular_searches(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the editors' popular search terms to every template as popular_searches.

    The list is lazy, so only a page that renders the search panel queries it.
    """
    return {
        "popular_searches": SimpleLazyObject(
            lambda: list(
                PopularSearch.objects.values_list("term", flat=True)[
                    :POPULAR_SEARCH_LIMIT
                ]
            )
        )
    }


def site(request: HttpRequest) -> dict[str, str]:
    """Expose the site's address as site_url and the page's own as canonical.

    canonical leaves out the query string, so a filtered, sorted or paged grid
    names its plain page; a view that passes its own canonical replaces it.
    """
    return {
        "site_url": settings.SITE_URL,
        "canonical": absolute_url(request.path),
    }
