from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from accounts.views.base import account_context, account_required
from catalog.models import Product
from catalog.selectors import list_products
from content.models import Craft
from orders.models import Order
from orders.selectors import (
    OrderDetail,
    get_order_detail,
    get_order_details,
    list_account_orders,
)
from quotes.selectors import list_open_quotes
from quotes.session import get_quote_tokens, get_request_user
from suppliers.selectors import annotate_sold_out

SUGGESTION_LIMIT = 4


@require_GET
@account_required
def orders(request: HttpRequest) -> HttpResponse:
    """Render the visitor's orders, newest first, below their open delivery prices.

    A visitor without orders sees a few pieces from the shop instead.
    """
    details = get_order_details(orders=list(list_account_orders(user=request.user)))
    context = {
        **account_context(request, section="orders"),
        "order_count": len(details),
        "orders": details,
        "quotes": list_open_quotes(
            user=get_request_user(request), tokens=get_quote_tokens(request)
        ).prefetch_related("lines__variant__product"),
        "now": timezone.now(),
        "suggestions": []
        if details
        else annotate_sold_out(products=list_products()).filter(is_sold_out=False)[
            :SUGGESTION_LIMIT
        ],
    }
    return render(request, "accounts/pages/orders.html", context)


@require_GET
@account_required
def order(request: HttpRequest, number: int) -> HttpResponse:
    """Render one of the visitor's orders: progress, parcels, payment and totals.

    Once something has shipped, the page also points to the care notes of a
    material in the order.

    Raises:
        Http404: when the visitor has no order with that number.
    """
    found = get_object_or_404(
        Order.objects.select_related("shipping_address", "billing_address"),
        pk=number,
        user=request.user,
    )
    detail = get_order_detail(order=found)
    craft, care_product = _care(detail=detail) if detail.shipped_count else (None, None)
    context = {
        **account_context(request, section="orders"),
        "detail": detail,
        "now": timezone.now(),
        "craft": craft,
        "care_product": care_product,
    }
    return render(request, "accounts/pages/order.html", context)


def _care(*, detail: OrderDetail) -> tuple[Craft | None, Product | None]:
    """Return the care notes of a material in the order, with a piece made of it."""
    pieces = {
        material.pk: line.variant.product
        for line in detail.lines
        if line.variant and line.variant.product.is_published
        for material in line.variant.product.materials
    }
    if not pieces:
        return None, None
    craft = (
        Craft.objects.filter(material_id__in=list(pieces))
        .exclude(care_text="")
        .select_related("material")
        .first()
    )
    if craft is None:
        return None, None
    return craft, pieces[craft.material_id]
