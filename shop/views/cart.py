from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from analytics.conversions import Conversion
from analytics.events import Event, piece_properties, track
from analytics.pixels import piece, track_conversion
from cart.exceptions import ProductUnavailableError, QuantityUnavailableError
from cart.models import Cart, CartLine
from cart.selectors import get_cart_delivery, get_cart_summary, list_cart_suggestions
from cart.services import add_to_cart, set_cart_line_quantity
from cart.session import get_or_create_request_cart, get_request_cart
from catalog.models import Product
from common.exceptions import BusinessError
from common.htmx import add_trigger, wants_fragment
from common.templatetags.formats import without_article
from shipping.session import get_visitor_country
from shop.forms import AddToCartForm, CartLineQuantityForm


@require_GET
@never_cache
def cart_drawer(request: HttpRequest) -> HttpResponse:
    """Render the cart region, or for a plain request the cart page.

    The drawer asks for the region when the browser restores a page from its
    back/forward cache. The page is where the header's cart link and the cart
    forms lead while the page's scripts are not running.
    """
    return _render_cart(request, cart=get_request_cart(request))


@require_POST
@never_cache
def cart_add(request: HttpRequest) -> HttpResponse:
    """Add the posted variant to the visitor's cart and render the cart region.

    The cart is created on the first add. The response asks the page to open the
    drawer, where a broken business rule shows its message in place of the
    "added" notice. A plain post is sent on to the cart page once added, or shown
    the cart page with the message.

    Returns:
        The cart region, or 400 when the posted variant or quantity is malformed.
    """
    form = AddToCartForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    cart = get_or_create_request_cart(request)
    error = ""
    try:
        add_to_cart(cart=cart, **form.cleaned_data)
    except BusinessError as exc:
        error = _error_text(exc, product=form.cleaned_data["variant"].product)
    response = (
        redirect("shop:cart")
        if not error and not wants_fragment(request)
        else _render_cart(
            request,
            cart=cart,
            error=error,
            is_added=not error,
            is_changed=not error,
            opens=True,
        )
    )
    if not error:
        track(
            response,
            Event.CART_ITEM_ADDED,
            quantity=form.cleaned_data["quantity"],
            **piece_properties(form.cleaned_data["variant"]),
        )
        track_conversion(
            request,
            response,
            Conversion.ADD_TO_CART,
            items=[piece(**form.cleaned_data)],
        )
    return response


@require_POST
@never_cache
def cart_line_update(request: HttpRequest, pk: int) -> HttpResponse:
    """Set the quantity of one of the visitor's cart lines and render the cart region.

    A quantity of 0 removes the line and offers to undo that while its piece can
    still be bought. A line that is already gone or belongs to another cart
    changes nothing, so repeated requests are harmless.

    Returns:
        The cart region, or 400 when the posted quantity is malformed.
    """
    form = CartLineQuantityForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    cart = get_request_cart(request)
    line = (
        CartLine.objects.filter(pk=pk, cart=cart)
        .select_related("variant__product__product_type")
        .first()
        if cart
        else None
    )
    error = ""
    removed = kept = None
    is_changed = False
    if line:
        try:
            kept = set_cart_line_quantity(line=line, **form.cleaned_data)
        except BusinessError as exc:
            error = _error_text(exc, product=line.variant.product)
        else:
            is_changed = True
            if kept is None and line.variant.product.is_published:
                removed = line
    response = _render_cart(
        request, cart=cart, error=error, removed=removed, is_changed=is_changed
    )
    if line and is_changed and kept is None:
        track(response, Event.CART_ITEM_REMOVED, **piece_properties(line.variant))
    return response


def _render_cart(
    request: HttpRequest,
    *,
    cart: Cart | None,
    error: str = "",
    is_added: bool = False,
    removed: CartLine | None = None,
    is_changed: bool = False,
    opens: bool = False,
) -> HttpResponse:
    """Render the cart region with the header's cart button and the piece count.

    A plain request gets the whole cart page instead.

    Args:
        request: The current request.
        cart: Cart to show; None shows the empty state.
        error: Message for the customer about a change that was refused.
        is_added: Show the "added" notice.
        removed: Deleted line to offer an undo for.
        is_changed: Tell the page the cart changed, through the cart:change event.
        opens: Ask the page to open the drawer, through the cart:open event.
    """
    summary = get_cart_summary(cart=cart)
    context = {
        "cart_summary": summary,
        "cart_delivery": get_cart_delivery(
            summary=summary, country=get_visitor_country(request)
        ),
        "cart_suggestions": list_cart_suggestions(summary=summary),
        "cart_error": error,
        "is_added": is_added,
        "removed": removed,
    }
    if not wants_fragment(request):
        return render(request, "shop/pages/cart.html", context)
    response = render(request, "shop/partials/cart_drawer.html#response", context)
    if is_changed:
        add_trigger(response, "cart:change")
    if opens:
        add_trigger(response, "cart:open")
    return response


def _error_text(error: BusinessError, *, product: Product) -> str:
    """Word a cart error for the customer, naming the piece instead of its SKU."""
    name = without_article(product.name)
    if isinstance(error, QuantityUnavailableError):
        available = (error.params or {}).get("available")
        if available:
            return f"Only {available} of {name} available."
        return f"{name} is sold out."
    if isinstance(error, ProductUnavailableError):
        return f"{name} is no longer available."
    return error.messages[0]
