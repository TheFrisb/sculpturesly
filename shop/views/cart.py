from django.core.exceptions import BadRequest
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from analytics.conversions import Conversion
from analytics.events import Event, piece_properties, track
from analytics.pixels import piece, track_conversion
from cart.exceptions import (
    CartGoneError,
    ProductUnavailableError,
    QuantityUnavailableError,
)
from cart.models import Cart, CartLine
from cart.selectors import get_cart_summary
from cart.services import (
    add_to_cart,
    remove_sold_out_lines,
    restore_cart_line,
    set_cart_line_quantity,
)
from cart.session import get_or_create_request_cart, get_request_cart
from catalog.models import Product, ProductVariant
from common.exceptions import BusinessError
from common.htmx import add_trigger, redirect_page, wants_fragment
from common.templatetags.formats import without_article
from quotes.selectors import get_cart_offer
from shipping.session import get_visitor_country, remember_visitor_country
from shop.cart_layout import RemovedLine
from shop.forms import (
    AddToCartForm,
    CartCountryForm,
    CartLineQuantityForm,
    RestoreLineForm,
)

NEXT_PAGES = {
    "checkout": "checkout:checkout",
    "ask": "checkout:quote-request",
    "ask-all": "checkout:quote-request",
}
WHOLE_CART_QUERY = "?pieces=all"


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
    and a title and status naming the piece. A plain post redirects to the cart page.
    Business rule errors are rendered with status 200.

    Raises:
        BadRequest: when the posted variant or quantity is malformed.
    """
    form = AddToCartForm(request.POST)
    if not form.is_valid():
        raise BadRequest("Malformed cart form")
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
def cart_restore(request: HttpRequest) -> HttpResponse:
    """Put a piece that was just removed back in its place.

    Counted as an add in our own figures, which counted the removal, but not sent to the
    ad platforms: the buyer adds nothing new.

    Raises:
        BadRequest: when the posted line is malformed.
    """
    form = RestoreLineForm(request.POST)
    if not form.is_valid():
        raise BadRequest("Malformed cart form")
    variant = form.cleaned_data["variant"]
    cart = get_or_create_request_cart(request)
    error = ""
    try:
        restore_cart_line(cart=cart, **form.cleaned_data)
    except BusinessError as exc:
        error = _error_text(exc, product=variant.product)
    if not error and not wants_fragment(request):
        return redirect("shop:cart")
    response = _render_cart(
        request,
        cart=cart,
        error=error,
        restored=None if error else variant,
        is_changed=not error,
    )
    if not error:
        track(
            response,
            Event.CART_ITEM_ADDED,
            quantity=form.cleaned_data["quantity"],
            **piece_properties(variant),
        )
    return response


@require_POST
@never_cache
def cart_line_update(request: HttpRequest, pk: int) -> HttpResponse:
    """Set the quantity of one of the visitor's cart lines; 0 removes it.

    Renders the cart page, or the cart region for htmx. A removed line is passed to the
    template, which keeps its place with a way to put it back while the product is
    published. A line that is missing or in another cart is ignored, so repeated
    requests are idempotent.

    Raises:
        BadRequest: when the posted quantity is malformed.
    """
    form = CartLineQuantityForm(request.POST)
    if not form.is_valid():
        raise BadRequest("Malformed cart form")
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
                removed = RemovedLine(
                    pk=pk,
                    variant=line.variant,
                    quantity=line.quantity,
                    added_at=line.created_at,
                )
    response = _render_cart(
        request, cart=cart, error=error, removed=removed, is_changed=is_changed
    )
    if line and is_changed and kept is None:
        track(response, Event.CART_ITEM_REMOVED, **piece_properties(line.variant))
    return response


@require_POST
@never_cache
def cart_country(request: HttpRequest) -> HttpResponse:
    """Remember the delivery country picked in the cart and price the cart for it.

    An unknown country changes nothing.
    """
    form = CartCountryForm(request.POST)
    if form.is_valid():
        remember_visitor_country(request, form.cleaned_data["country"])
    if not wants_fragment(request):
        return redirect("shop:cart")
    return _render_cart(request, cart=get_request_cart(request))


@require_POST
@never_cache
def cart_continue(request: HttpRequest) -> HttpResponse:
    """Take the sold-out pieces out of the cart and go on to the page named by next.

    The cart leads here only while it shows a piece as sold out, so the buyer has seen
    that the order goes on without it.

    Raises:
        BadRequest: when next is none of NEXT_PAGES.
    """
    step = request.POST.get("next", "")
    if step not in NEXT_PAGES:
        raise BadRequest("Malformed cart form")
    cart = get_request_cart(request)
    if cart is not None:
        try:
            remove_sold_out_lines(cart=cart)
        except CartGoneError:
            return redirect_page(request, "shop:cart")
    query = WHOLE_CART_QUERY if step == "ask-all" else ""
    return redirect_page(request, f"{reverse(NEXT_PAGES[step])}{query}")


def _render_cart(
    request: HttpRequest,
    *,
    cart: Cart | None,
    error: str = "",
    added: ProductVariant | None = None,
    restored: ProductVariant | None = None,
    removed: RemovedLine | None = None,
    is_changed: bool = False,
    opens: bool = False,
) -> HttpResponse:
    """Render the cart page, or the cart region for htmx.

    Args:
        cart: Cart to show; None for the empty state.
        error: Customer-facing reason a change was refused.
        added: Variant just added, which the title and the status name.
        restored: Variant just put back, which the status names.
        removed: Deleted line that keeps its place, with a way to put it back.
        is_changed: Trigger cart:change on an htmx response.
        opens: Trigger cart:open on an htmx response.
    """
    summary = get_cart_summary(cart=cart)
    changed = added or restored
    context = {
        "cart_summary": summary,
        "cart_offer": get_cart_offer(
            cart=cart, country=get_visitor_country(request), leaves_sold_out=True
        ),
        "cart_error": error,
        "cart_added": added,
        "cart_restored": restored,
        "cart_changed_id": changed.pk if changed else None,
        "cart_removed": removed,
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
