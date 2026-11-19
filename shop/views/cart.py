from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST

from cart.models import Cart, CartLine
from cart.selectors import get_cart_summary
from cart.services import add_to_cart, set_cart_line_quantity
from cart.session import get_or_create_request_cart, get_request_cart
from common.exceptions import BusinessError
from shop.forms import AddToCartForm, CartLineQuantityForm


@require_GET
def cart_drawer(request: HttpRequest) -> HttpResponse:
    """Render the cart drawer for the visitor's current cart."""
    return _render_drawer(request, cart=get_request_cart(request))


@require_POST
def cart_add(request: HttpRequest) -> HttpResponse:
    """Add the posted variant to the visitor's cart and render the drawer.

    The cart is created on the first add; a broken business rule re-renders the
    drawer with its message as error.

    Returns:
        The drawer, or 400 when the posted variant or quantity is malformed.
    """
    form = AddToCartForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    cart = get_or_create_request_cart(request)
    error = ""
    try:
        add_to_cart(cart=cart, **form.cleaned_data)
    except BusinessError as exc:
        error = exc.messages[0]
    return _render_drawer(request, cart=cart, error=error, is_added=not error)


@require_POST
def cart_line_update(request: HttpRequest, pk: int) -> HttpResponse:
    """Set the quantity of one of the visitor's cart lines and render the drawer.

    A quantity of 0 removes the line; a line that is already gone or belongs to
    another cart changes nothing, so repeated requests are harmless.

    Returns:
        The drawer, or 400 when the posted quantity is malformed.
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
    if line:
        try:
            set_cart_line_quantity(line=line, **form.cleaned_data)
        except BusinessError as exc:
            error = exc.messages[0]
    return _render_drawer(request, cart=cart, error=error)


def _render_drawer(
    request: HttpRequest,
    *,
    cart: Cart | None,
    error: str = "",
    is_added: bool = False,
) -> HttpResponse:
    """Render the drawer partial with the cart's summary as cart_summary."""
    context = {
        "cart_summary": get_cart_summary(cart=cart),
        "cart_error": error,
        "is_added": is_added,
    }
    return render(request, "shop/partials/cart_drawer.html", context)
