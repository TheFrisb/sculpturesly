from django.conf import settings
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from cart.models import Cart
from cart.selectors import get_cart_delivery, get_cart_summary
from cart.session import get_request_cart
from common.seo import absolute_url
from discovery.selectors import get_menu
from shipping.session import get_visitor_country


def menu(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the entries of the menus to templates as menu, a discovery Menu."""
    return {"menu": SimpleLazyObject(get_menu)}


def cart_summary(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the visitor's cart summary and its delivery to templates.

    cart_summary is a CartSummary and cart_delivery the DeliveryEstimate to the
    visitor's country or None. Both are lazy, and a view's own context overrides them.
    """
    summary = SimpleLazyObject(lambda: get_cart_summary(cart=_visitor_cart(request)))
    return {
        "cart_summary": summary,
        "cart_delivery": SimpleLazyObject(
            lambda: get_cart_delivery(
                summary=summary, country=get_visitor_country(request)
            )
        ),
    }


def _visitor_cart(request: HttpRequest) -> Cart | None:
    """Return the visitor's cart; None when the request was refused before auth ran."""
    if not hasattr(request, "user"):
        return None
    return get_request_cart(request)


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
