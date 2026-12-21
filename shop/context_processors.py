from django.conf import settings
from django.db.models import Exists, OuterRef, Prefetch, Q
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from cart.models import Cart
from cart.selectors import get_cart_delivery, get_cart_summary, list_cart_suggestions
from cart.session import get_request_cart
from catalog.models import Category, Collection, Product
from common.seo import absolute_url
from content.models import PopularSearch
from shipping.session import get_visitor_country

POPULAR_SEARCH_LIMIT = 5


def categories(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the active top-level categories to templates as categories.

    Each has as subcategories its active subcategories that hold a listed piece,
    their own or one of a category under them, so a menu never leads to an empty
    page. Lazy and evaluated at most once per request.
    """
    listed = Product.objects.filter(
        Q(category=OuterRef("pk")) | Q(category__parent=OuterRef("pk")),
        is_published=True,
        is_adult=False,
    )
    return {
        "categories": SimpleLazyObject(
            lambda: list(
                Category.objects.filter(parent=None, is_active=True).prefetch_related(
                    Prefetch(
                        "children",
                        queryset=Category.objects.filter(
                            Exists(listed), is_active=True
                        ),
                        to_attr="subcategories",
                    )
                )
            )
        )
    }


def collections(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the published collections to templates as collections.

    Lazy and evaluated at most once per request.
    """
    return {
        "collections": SimpleLazyObject(
            lambda: list(
                Collection.objects.filter(is_published=True).only("name", "slug")
            )
        )
    }


def cart_summary(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the visitor's cart summary, delivery and suggestions to templates.

    cart_summary is a CartSummary, cart_delivery the DeliveryEstimate to the visitor's
    country or None, and cart_suggestions the products from list_cart_suggestions. All
    are lazy, and a view's own context overrides them.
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
    """Return the visitor's cart; None when the request was refused before auth ran."""
    if not hasattr(request, "user"):
        return None
    return get_request_cart(request)


def popular_searches(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the first popular search terms to templates as popular_searches.

    Lazy and evaluated at most once per request.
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
    """Expose site-wide settings and the page's canonical URL to templates.

    canonical omits the query string, so filtered, sorted and paged listings share one
    URL; a view's own context overrides it. welcome_percent is 0 when there is no
    welcome discount, and turnstile_site_key is "" while the human check is off.
    """
    return {
        "site_url": settings.SITE_URL,
        "canonical": absolute_url(request.path),
        "welcome_percent": settings.WELCOME_DISCOUNT_PERCENT,
        "turnstile_site_key": settings.TURNSTILE_SITE_KEY,
    }
