from django.conf import settings
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from cart.models import Cart
from cart.selectors import get_cart_summary
from cart.session import get_request_cart
from common.seo import absolute_url
from discovery.selectors import get_menu
from quotes.selectors import get_cart_offer
from shipping.selectors import get_delivery_choices
from shipping.session import get_visitor_country


def menu(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the entries of the menus to templates as menu, a discovery Menu."""
    return {"menu": SimpleLazyObject(get_menu)}


def cart_summary(request: HttpRequest) -> dict[str, SimpleLazyObject]:
    """Expose the visitor's cart summary and what it can do next to templates.

    cart_summary is a CartSummary of every piece, cart_offer the CartOffer for the
    visitor's country, without the sold-out pieces, and cart_destinations the
    DeliveryChoices to pick another country from. All are lazy, and a view's own context
    overrides them.
    """
    return {
        "cart_summary": SimpleLazyObject(
            lambda: get_cart_summary(cart=_visitor_cart(request))
        ),
        "cart_offer": SimpleLazyObject(
            lambda: get_cart_offer(
                cart=_visitor_cart(request),
                country=get_visitor_country(request),
                leaves_sold_out=True,
            )
        ),
        "cart_destinations": SimpleLazyObject(get_delivery_choices),
    }


def _visitor_cart(request: HttpRequest) -> Cart | None:
    """Return the visitor's cart; None when the request was refused before auth ran."""
    if not hasattr(request, "user"):
        return None
    return get_request_cart(request)


def site(request: HttpRequest) -> dict[str, str | int]:
    """Expose site-wide settings and the page's canonical URL to templates.

    canonical omits the query string, so filtered and sorted listings share one URL; a
    view's own context overrides it, as the later pages of a listing do.
    welcome_percent is 0 when there is no welcome discount, turnstile_site_key is ""
    while the human check is off, and contact_phone and contact_email are "" until they
    are set.
    """
    return {
        "site_url": settings.SITE_URL,
        "canonical": absolute_url(request.path),
        "currency": settings.STORE_CURRENCY,
        "welcome_percent": settings.WELCOME_DISCOUNT_PERCENT,
        "turnstile_site_key": settings.TURNSTILE_SITE_KEY,
        "contact_phone": settings.CONTACT_PHONE,
        "contact_email": settings.CONTACT_EMAIL,
    }
