from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from analytics.conversions import Conversion
from analytics.events import Event, piece_properties, track
from analytics.pixels import piece, track_conversion
from cart.exceptions import ProductUnavailableError, QuantityUnavailableError
from cart.models import Cart, CartLine
from cart.selectors import get_cart_delivery, get_cart_summary
from cart.services import add_to_cart, set_cart_line_quantity
from cart.session import get_or_create_request_cart, get_request_cart
from catalog.models import Product, ProductVariant
from common.exceptions import BusinessError
from common.htmx import add_trigger, wants_fragment
from common.templatetags.formats import without_article
from shipping.session import get_visitor_country
from shop.forms import AddToCartForm, CartLineQuantityForm


@require_GET
@never_cache
def cart_drawer(request: HttpRequest) -> HttpResponse:
    """Render the cart page, or the cart region for htmx."""
    return _render_cart(request, cart=get_request_cart(request))


@require_POST
@never_cache
def cart_add(request: HttpRequest) -> HttpResponse:
    """Add the posted variant to the visitor's cart, creating the cart if needed.

    htmx receives the cart region with a cart:open event, and on success cart:change
    and a notice naming the piece. A plain post redirects to the cart page. Business
    rule errors are rendered with status 200.

    Returns:
        The response, or 400 when the posted variant or quantity is malformed.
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
            added=None if error else form.cleaned_data["variant"],
            added_quantity=form.cleaned_data["quantity"],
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
    """Set the quantity of one of the visitor's cart lines; 0 removes it.

    Renders the cart page, or the cart region for htmx. A removed line is passed to the
    template for undo while its product is published. A line that is missing or in
    another cart is ignored, so repeated requests are idempotent.

    Returns:
        The response, or 400 when the posted quantity is malformed.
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
    added: ProductVariant | None = None,
    added_quantity: int = 0,
    removed: CartLine | None = None,
    is_changed: bool = False,
    opens: bool = False,
) -> HttpResponse:
    """Render the cart page, or the cart region for htmx.

    Args:
        request: The current request.
        cart: Cart to show; None for the empty state.
        error: Customer-facing reason a change was refused.
        added: Variant just added, whose line the "added" notice shows.
        added_quantity: Units of it that were added.
        removed: Deleted line to offer an undo for.
        is_changed: Trigger cart:change on an htmx response.
        opens: Trigger cart:open on an htmx response.
    """
    summary = get_cart_summary(cart=cart)
    added_id = added.pk if added else None
    context = {
        "cart_summary": summary,
        "cart_delivery": get_cart_delivery(
            summary=summary, country=get_visitor_country(request)
        ),
        "cart_error": error,
        "added": next(
            (priced for priced in summary.lines if priced.line.variant_id == added_id),
            None,
        ),
        "added_quantity": added_quantity,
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
    """Return the customer-facing text of a cart error, with the product's name."""
    name = without_article(product.name)
    if isinstance(error, QuantityUnavailableError):
        available = (error.params or {}).get("available")
        if available:
            return f"Only {available} of {name} available."
        return f"{name} is sold out."
    if isinstance(error, ProductUnavailableError):
        return f"{name} is no longer available."
    return error.messages[0]
