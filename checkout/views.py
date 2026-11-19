import json
from contextlib import suppress
from uuid import UUID

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from cart.exceptions import ProductUnavailableError, QuantityUnavailableError
from cart.models import Cart
from cart.selectors import get_cart_summary, get_cart_totals
from cart.services import set_checkout_details
from cart.session import adopt_guest_cart, get_request_cart
from catalog.selectors import list_products
from checkout.forms import CheckoutForm, initial_details
from common.countries import COUNTRIES
from common.exceptions import BusinessError
from common.htmx import render_page, wants_fragment
from orders.exceptions import DeliveryUnavailableError, OrderCanceledError
from orders.models import Order
from orders.selectors import get_order_detail
from orders.services import place_order, reopen_checkout
from payments.exceptions import PaymentUnavailableError
from payments.models import Payment
from payments.services import cancel_payment, start_payment, sync_payment
from shipping.selectors import DeliveryProblem
from suppliers.selectors import annotate_sold_out

ORDER_SESSION_KEY = "checkout_order"
SUGGESTION_LIMIT = 4
UNPAID_NOTICE = "unpaid"
UNAVAILABLE_ERROR = (
    "Some pieces in your cart are no longer available in that number. "
    "Adjust your cart to continue."
)
UNDELIVERABLE_ERROR = "Your cart can't be delivered to this address as it is."
UNCHECKED_ERROR = (
    "We couldn't check your payment just now. Reload the page in a moment."
)
SETTLED_STATUSES = (
    Payment.Status.PROCESSING,
    Payment.Status.PAID,
    Payment.Status.PARTIALLY_PAID,
)


@never_cache
@require_http_methods(["GET", "POST"])
def checkout(request: HttpRequest) -> HttpResponse:
    """Render the checkout page, or place the order it posts and start its payment.

    A visitor who comes back from the payment page without paying, by its back
    link, the browser's Back button or a new visit, gets the order reopened: the
    cart, email and addresses return with a notice. A posted form that breaks a
    business rule is rendered again with the reason, in a 200. htmx asks the
    same address for the order summary when the cart or the country changes.
    """
    if request.method == "POST":
        return _place(request)
    if wants_fragment(request):
        return _render(request, country=request.GET.get("shipping_country", ""))
    notice = error = ""
    order = _waiting_order(request)
    if order is not None:
        try:
            if _is_settled(order=order):
                return redirect("checkout:thank-you", token=order.token)
            notice = _reopen(request, order=order)
        except PaymentUnavailableError:
            error = UNCHECKED_ERROR
    return _render(request, notice=notice, error=error)


@never_cache
@require_GET
def thank_you(request: HttpRequest, token: UUID) -> HttpResponse:
    """Render the page a customer lands on after paying, for the order's token.

    The payment is checked with the provider once, so the page is right before
    the webhook arrives. While the payment is still being confirmed the page
    asks again every few seconds and reloads when it is through. An order that
    was canceled sends the visitor back to checkout.
    """
    order = get_object_or_404(
        Order.objects.select_related("shipping_address"), token=token
    )
    is_paid = order.payment_status == Order.PaymentStatus.PAID
    if wants_fragment(request):
        response = HttpResponse(status=204)
        if is_paid or order.status == Order.Status.CANCELED:
            response = HttpResponse()
            response["HX-Refresh"] = "true"
        return response
    if not is_paid:
        payment = Payment.objects.filter(order=order).order_by("-pk").first()
        with suppress(PaymentUnavailableError):
            if payment is not None:
                sync_payment(payment=payment)
                order.refresh_from_db(fields=["status", "payment_status"])
                is_paid = order.payment_status == Order.PaymentStatus.PAID
    if order.status == Order.Status.CANCELED:
        return redirect("checkout:checkout")
    if is_paid and request.session.get(ORDER_SESSION_KEY) == str(order.token):
        del request.session[ORDER_SESSION_KEY]
    detail = get_order_detail(order=order)
    address = order.shipping_address
    ordered = [line.variant.product_id for line in detail.lines if line.variant]
    context = {
        "order": order,
        "detail": detail,
        "is_paid": is_paid,
        "is_own": request.user.is_authenticated and order.user_id == request.user.pk,
        "piece_count": sum(line.quantity for line in detail.lines),
        "country_name": COUNTRIES.get(address.country, "") if address else "",
        "suggestions": annotate_sold_out(
            products=list_products().exclude(pk__in=ordered)
        ).filter(is_sold_out=False)[:SUGGESTION_LIMIT],
    }
    return render(request, "checkout/pages/thank_you.html", context)


def _place(request: HttpRequest) -> HttpResponse:
    """Handle the posted checkout form: place the order and open its payment page.

    A second post for a cart that was already ordered goes to the payment page
    the first one opened. When the provider cannot open one, the order is
    reopened so the customer keeps their cart.
    """
    cart = get_request_cart(request)
    form = CheckoutForm(request.POST)
    if cart is None:
        return _resume(request, form=form)
    if not form.is_valid():
        return _render(request, form=form)
    try:
        set_checkout_details(
            cart=cart,
            email=form.cleaned_data["email"],
            shipping_address=form.delivery_address(),
            billing_address=form.invoice_address(),
        )
        order = place_order(cart=cart)
    except Cart.DoesNotExist:
        return _resume(request, form=form)
    except BusinessError as exc:
        return _render(request, form=form, error=_error_text(exc), is_changed=True)
    request.session[ORDER_SESSION_KEY] = str(order.token)
    try:
        payment = start_payment(
            order=order,
            success_url=_absolute_url("checkout:thank-you", order.token),
            cancel_url=_absolute_url("checkout:checkout"),
        )
    except PaymentUnavailableError as exc:
        _reopen(request, order=order)
        return _render(request, form=form, error=exc.messages[0], is_changed=True)
    return _leave(request, url=payment.checkout_url)


def _resume(request: HttpRequest, *, form: CheckoutForm) -> HttpResponse:
    """Answer a post without a cart: go to the open payment page, if there is one."""
    order = _waiting_order(request)
    payment = (
        Payment.objects.filter(order=order, status=Payment.Status.PENDING)
        .exclude(checkout_url="")
        .first()
        if order
        else None
    )
    if payment is None:
        return _render(request, form=form)
    return _leave(request, url=payment.checkout_url)


def _waiting_order(request: HttpRequest) -> Order | None:
    """Return the order this visitor placed and has not paid yet, if any.

    The session forgets an order that is paid, canceled or gone.
    """
    token = request.session.get(ORDER_SESSION_KEY)
    if token is None:
        return None
    order = Order.objects.filter(
        token=token,
        status=Order.Status.UNCONFIRMED,
        payment_status=Order.PaymentStatus.UNPAID,
    ).first()
    if order is None:
        del request.session[ORDER_SESSION_KEY]
    return order


def _is_settled(*, order: Order) -> bool:
    """Close the order's payment page and tell whether the customer had paid on it.

    Raises:
        PaymentUnavailableError: when the provider cannot be reached, so the
            order must be left as it is.
    """
    payment = Payment.objects.filter(order=order).order_by("-pk").first()
    if payment is None:
        return False
    return cancel_payment(payment=payment).status in SETTLED_STATUSES


def _reopen(request: HttpRequest, *, order: Order) -> str:
    """Give the visitor the cart of an unpaid order back; return the notice to show."""
    request.session.pop(ORDER_SESSION_KEY, None)
    try:
        cart = reopen_checkout(order=order)
    except OrderCanceledError:
        return ""
    if cart.user_id is None:
        adopt_guest_cart(request, cart=cart)
    return UNPAID_NOTICE


def _render(
    request: HttpRequest,
    *,
    form: CheckoutForm | None = None,
    country: str = "",
    notice: str = "",
    error: str = "",
    is_changed: bool = False,
) -> HttpResponse:
    """Render the checkout page, or the part of it htmx asked for.

    Args:
        request: The current request.
        form: Posted form to show again with its errors; None for a fresh form
            filled from the cart or the signed-in user.
        country: Delivery country to quote for; read from the form when empty.
        notice: Name of a notice to show above the form.
        error: Message about an order that could not be placed.
        is_changed: Tell the page the cart may differ from what it shows,
            through the cart:change event.
    """
    cart = get_request_cart(request)
    if form is None:
        user = request.user if request.user.is_authenticated else None
        form = CheckoutForm(initial=initial_details(cart=cart, user=user))
    summary = get_cart_summary(cart=cart)
    country = country or form["shipping_country"].value() or ""
    totals = None
    if summary.lines and country in COUNTRIES:
        totals = get_cart_totals(summary=summary, country=country)
    problem = totals.shipping.problem if totals else None
    context = {
        "form": form,
        "cart_summary": summary,
        "countries": COUNTRIES.items(),
        "country_name": COUNTRIES.get(country, ""),
        "totals": totals,
        "total": totals.total if totals else summary.subtotal,
        "problem": problem,
        "freight_pieces": [
            item.variant.product
            for shipment in (totals.shipping.shipments if totals else [])
            if shipment.problem == DeliveryProblem.FREIGHT
            for item in shipment.items
            if item.variant.is_freight_only
        ],
        "can_pay": summary.is_purchasable and problem is None,
        "notice": notice,
        "error": error,
    }
    partial = "form" if request.method == "POST" else "refresh"
    response = render_page(
        request, "checkout/pages/checkout.html", context, partial=partial
    )
    if is_changed and wants_fragment(request):
        response["HX-Trigger"] = json.dumps({"cart:change": {"target": "body"}})
    return response


def _leave(request: HttpRequest, *, url: str) -> HttpResponse:
    """Send the browser to another address, also when htmx made the request."""
    if not wants_fragment(request):
        return redirect(url)
    response = HttpResponse()
    response["HX-Redirect"] = url
    return response


def _error_text(error: BusinessError) -> str:
    """Word an order error for the customer without naming SKUs."""
    if isinstance(error, (ProductUnavailableError, QuantityUnavailableError)):
        return UNAVAILABLE_ERROR
    if isinstance(error, DeliveryUnavailableError):
        return UNDELIVERABLE_ERROR
    return error.messages[0]


def _absolute_url(name: str, *args: object) -> str:
    """Return the full address of a named route, as the payment page needs it."""
    return f"{settings.SITE_URL}{reverse(name, args=args)}"
