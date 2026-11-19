from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from cart.selectors import get_cart_summary
from cart.session import get_request_cart
from catalog.models import Category


def categories(request: HttpRequest) -> dict[str, QuerySet[Category]]:
    """Expose the active top-level categories to every template as categories.

    The queryset is lazy, so a page that never iterates it runs no query.
    """
    return {"categories": Category.objects.filter(parent=None, is_active=True)}


def cart_summary(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the visitor's CartSummary to every template as cart_summary.

    The summary is lazy, so a page that never reads it runs no query, and a view
    that passes its own cart_summary replaces it.
    """
    return {
        "cart_summary": SimpleLazyObject(
            lambda: get_cart_summary(cart=get_request_cart(request))
        )
    }
