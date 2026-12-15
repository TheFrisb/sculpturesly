from django.conf import settings
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from cart.models import Cart
from cart.selectors import get_cart_delivery, get_cart_summary, list_cart_suggestions
from cart.session import get_request_cart
from catalog.models import Category, Collection
from common.seo import absolute_url
from content.models import PopularSearch
from shipping.session import get_visitor_country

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


def collections(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the published collections to every template as collections.

    Lazy like categories, for the header menu and the footer.
    """
    return {
        "collections": SimpleLazyObject(
            lambda: list(
                Collection.objects.filter(is_published=True).only("name", "slug")
            )
        )
    }


def cart_summary(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the visitor's CartSummary, its delivery and suggestions to templates.

    cart_summary is the CartSummary; cart_delivery is the DeliveryEstimate of
    its pieces to the visitor's country, or None; cart_suggestions are pieces
    from list_cart_suggestions. All are lazy, so a page that never reads them
    runs no query, and a view that passes its own replaces them. A request
    refused before its user was read, as one for a host the shop does not serve
    is, gets an empty summary.
    """
    summary = SimpleLazyObject(lambda: get_cart_summary(cart=_visitor_cart(request)))
    return {
        "cart_summary": summary,
        "cart_delivery": SimpleLazyObject(
            lambda: get_cart_delivery(
                summary=summary, country=get_visitor_country(request)
            )
        ),
        "cart_suggestions": SimpleLazyObject(
            lambda: list(list_cart_suggestions(summary=summary))
        ),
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


def site(request: HttpRequest) -> dict[str, str | int]:
    """Expose the site's address, the page's own, the discount and the human check.

    site_url is the site's address; canonical, the page's, leaves out the query
    string, so a filtered, sorted or paged grid names its plain page, and a view
    that passes its own canonical replaces it. welcome_percent is what the
    newsletter's welcome code takes off, 0 when there is none. turnstile_site_key
    is the key the browser fetches human-check tokens with, "" while the check
    is off.
    """
    return {
        "site_url": settings.SITE_URL,
        "canonical": absolute_url(request.path),
        "welcome_percent": settings.WELCOME_DISCOUNT_PERCENT,
        "turnstile_site_key": settings.TURNSTILE_SITE_KEY,
    }
