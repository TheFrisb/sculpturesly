import logging
from contextlib import suppress
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.exceptions import EmailTakenError
from accounts.models import User
from accounts.services import register_user
from analytics.campaigns import get_campaign
from analytics.conversions import Conversion, Item
from analytics.events import Event, page_events, track
from analytics.pixels import page_conversion, read_visitor, track_conversion
from analytics.services import queue_order_placed, remember_order_visitor
from cart.exceptions import ProductUnavailableError, QuantityUnavailableError
from cart.models import Cart
from cart.selectors import CartSummary, get_cart_summary, get_cart_totals
from cart.services import set_checkout_details, set_discount_code
from cart.session import adopt_guest_cart, get_request_cart
from catalog.selectors import list_products
from checkout.forms import (
    CheckoutForm,
    DiscountForm,
    OrderAccountForm,
    initial_details,
)
from common.countries import COUNTRIES
from common.exceptions import BusinessError
from common.htmx import add_trigger, redirect_page, render_page, wants_fragment
from newsletter.services import subscribe
from orders.exceptions import DeliveryUnavailableError, OrderCanceledError
from orders.models import Order
from orders.selectors import get_order_detail
from orders.services import place_order, reopen_checkout
from orders.templatetags.orders import order_path
from payments.exceptions import PaymentUnavailableError
from payments.models import Payment
from payments.services import cancel_payment, start_payment, sync_payment
from shipping.selectors import DeliveryProblem, estimate_shipping
from shipping.session import get_visitor_country, remember_visitor_country
from suppliers.selectors import annotate_sold_out

logger = logging.getLogger(__name__)

ORDER_SESSION_KEY = "checkout_order"
SUGGESTION_LIMIT = 4
NAME_LENGTH = 150
UNPAID_NOTICE = "unpaid"
LATE_PAYMENT_NOTICE = "late_payment"
MISMATCH_NOTICE = "payment_mismatch"
REFUNDED_NOTICE = "payment_refunded"
UNAVAILABLE_ERROR = (
    "Some pieces in your cart are no longer available in that number. "
    "Adjust your cart to continue."
)
UNDELIVERABLE_ERROR = "Your cart can't be delivered to this address as it is."
UNCHECKED_ERROR = (
    "We couldn't check your payment just now. Reload the page in a moment."
)
CONFIRMED_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
)
REFUND_STATUSES = (Payment.Status.REFUNDED, Payment.Status.PARTIALLY_REFUNDED)
SETTLED_STATUSES = (
    Payment.Status.PROCESSING,
    Payment.Status.PAID,
    Payment.Status.PARTIALLY_PAID,
    *REFUND_STATUSES,
)
PAYMENT_CONFIRMED = "confirmed"
PAYMENT_REFUNDED = "refunded"
PAYMENT_MISMATCH = "mismatch"
PAYMENT_CONFIRMING = "confirming"


@never_cache
@require_http_methods(["GET", "POST"])
def checkout(request: HttpRequest) -> HttpResponse:
    """Render the checkout page, or place the order it posts and start its payment.

    A visitor who comes back from the payment page without paying, by its back
    link, the browser's Back button or a new visit, gets the order reopened: the
    cart, email and addresses return with a notice. That also holds once, for an
    order the unpaid-order sweep canceled meanwhile. A posted form that breaks a
    business rule is rendered again with the reason, in a 200. Money that came
    for a canceled order, or not matching its total, waits for a person, and money
    a person refunded is not taken for a payment that never happened: the visitor
    is told, and the session forgets the order. htmx asks the same address for the
    order summary when the cart or the country changes.
    """
    if request.method == "POST":
        return _place(request)
    if wants_fragment(request):
        return _render(request, country=request.GET.get("shipping_country", ""))
    notice = error = ""
    order = _waiting_order(request)
    if order is not None:
        try:
            status = _settled_status(order=order)
            if status is None:
                notice = _reopen(request, order=order)
            elif status in REFUND_STATUSES:
                request.session.pop(ORDER_SESSION_KEY, None)
                notice = REFUNDED_NOTICE
            elif order.status == Order.Status.CANCELED:
                request.session.pop(ORDER_SESSION_KEY, None)
                notice = LATE_PAYMENT_NOTICE
            elif status == Payment.Status.PARTIALLY_PAID:
                request.session.pop(ORDER_SESSION_KEY, None)
                notice = MISMATCH_NOTICE
            else:
                return redirect("checkout:thank-you", token=order.token)
        except PaymentUnavailableError:
            error = UNCHECKED_ERROR
    return _render(request, notice=notice, error=error, is_opening=True)


@require_POST
def discount(request: HttpRequest) -> HttpResponse:
    """Apply the posted discount code to the visitor's cart, or take it off.

    Answers with the order summary: the code's discount, or the reason the code
    was refused under the box, and a refused code is not kept. An empty code takes
    the cart's code off.
    """
    cart = get_request_cart(request)
    form = DiscountForm(request.POST)
    error = applied_code = refused_code = ""
    if cart is not None and form.is_valid():
        try:
            cart = set_discount_code(cart=cart, code=form.cleaned_data["discount_code"])
        except BusinessError as exc:
            error = exc.messages[0]
            refused_code = exc.code
        else:
            applied_code = cart.discount_code
    response = _render(
        request,
        country=request.POST.get("shipping_country", ""),
        discount_error=error,
    )
    if applied_code:
        track(response, Event.DISCOUNT_APPLIED, code=applied_code)
    if refused_code:
        track(response, Event.DISCOUNT_REFUSED, reason=refused_code)
    return response


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def thank_you(request: HttpRequest, token: UUID) -> HttpResponse:
    """Render the page a customer lands on after paying, for the order's token.

    The payment is checked with the provider once, so the page is right before the
    webhook arrives. While the payment is still being confirmed the page asks again
    every few seconds and reloads when that changes. A canceled unpaid order sends
    the visitor back to checkout; a refunded one, or one whose money did not match
    its total, says so (_payment_state). A guest can keep the order in an account:
    the password they post creates one under the order's email, and confirming
    that email brings the order into it.
    """
    order = get_object_or_404(
        Order.objects.select_related("shipping_address"), token=token
    )
    if request.method == "POST":
        return _keep_order(request, order=order)
    if wants_fragment(request):
        response = HttpResponse(status=204)
        if (
            order.status == Order.Status.CANCELED
            or _payment_state(order=order) != PAYMENT_CONFIRMING
        ):
            response = HttpResponse()
            response["HX-Refresh"] = "true"
        return response
    if order.payment_status == Order.PaymentStatus.UNPAID:
        payment = Payment.objects.filter(order=order).order_by("-pk").first()
        with suppress(PaymentUnavailableError):
            if payment is not None:
                sync_payment(payment=payment)
                order.refresh_from_db(fields=["status", "payment_status"])
    if (
        order.status == Order.Status.CANCELED
        and order.payment_status == Order.PaymentStatus.UNPAID
    ):
        return redirect("checkout:checkout")
    if _payment_state(order=order) != PAYMENT_CONFIRMING and request.session.get(
        ORDER_SESSION_KEY
    ) == str(order.token):
        del request.session[ORDER_SESSION_KEY]
    return _render_thank_you(request, order=order)


@never_cache
@require_http_methods(["GET", "POST"])
def resume(request: HttpRequest, token: UUID) -> HttpResponse:
    """Take a customer back to checkout to pay an order they left unpaid.

    The checkout page then closes the order's payment page and reopens the order,
    as it does for a customer who comes back from the payment page. An order of an
    account can only be resumed by that account. A GET, the link in the email
    the unpaid-order sweep sends, asks first, because mail scanners open links
    and the cart comes back only once; a signed-out owner is sent to sign in.
    """
    order = get_object_or_404(Order, token=token)
    if order.user_id is not None and order.user_id != request.user.pk:
        if request.method == "GET" and not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "accounts:sign-in")
        raise Http404
    if request.method == "GET":
        if order.payment_status != Order.PaymentStatus.UNPAID:
            return redirect(order_path(order))
        return render(request, "checkout/pages/resume.html", {"order": order})
    request.session[ORDER_SESSION_KEY] = str(order.token)
    return redirect("checkout:checkout")


def _keep_order(request: HttpRequest, *, order: Order) -> HttpResponse:
    """Create an account under the order's email with the posted password.

    The account box then shows the next step for whichever account now has that
    email: confirm the address, or sign in.
    """
    form = OrderAccountForm(request.POST)
    is_created = False
    if form.is_valid() and not request.user.is_authenticated:
        address = order.shipping_address
        try:
            register_user(
                email=order.email,
                password=form.cleaned_data["password"],
                first_name=address.first_name[:NAME_LENGTH] if address else "",
                last_name=address.last_name[:NAME_LENGTH] if address else "",
            )
        except EmailTakenError:
            pass
        except ValidationError as exc:
            form.add_error("password", exc)
        else:
            is_created = True
    response = _render_thank_you(request, order=order, account_form=form)
    if is_created:
        track_conversion(
            request, response, Conversion.COMPLETE_REGISTRATION, email=order.email
        )
    return response


def _render_thank_you(
    request: HttpRequest,
    *,
    order: Order,
    account_form: OrderAccountForm | None = None,
) -> HttpResponse:
    """Render the thank-you page, or only its account box when htmx asked for it.

    Args:
        request: The current request.
        order: Order the page is about, with its shipping address loaded.
        account_form: Posted password to show again with its error; None for an
            empty one.
    """
    context: dict[str, Any] = {
        "order": order,
        "is_own": request.user.is_authenticated and order.user_id == request.user.pk,
        "order_account": (
            None
            if request.user.is_authenticated
            else User.objects.filter(email=order.email.strip().lower()).first()
        ),
        "account_form": account_form or OrderAccountForm(),
    }
    if not wants_fragment(request):
        detail = get_order_detail(order=order)
        address = order.shipping_address
        ordered = [line.variant.product_id for line in detail.lines if line.variant]
        state = _payment_state(order=order)
        context |= {
            "detail": detail,
            "is_paid": state == PAYMENT_CONFIRMED,
            "is_refunded": state == PAYMENT_REFUNDED,
            "is_mismatch": state == PAYMENT_MISMATCH,
            "is_confirming": state == PAYMENT_CONFIRMING,
            "country_name": COUNTRIES.get(address.country, "") if address else "",
            "suggestions": annotate_sold_out(
                products=list_products().exclude(pk__in=ordered)
            ).filter(is_sold_out=False)[:SUGGESTION_LIMIT],
        }
    return render_page(
        request, "checkout/pages/thank_you.html", context, partial="account"
    )


def _place(request: HttpRequest) -> HttpResponse:
    """Handle the posted checkout form: place the order and open its payment page.

    A second post for a cart that was already ordered goes to the payment page
    the first one opened. When the provider cannot open one, the order is
    reopened so the customer keeps their cart. A ticked wants_news signs the
    order's address up for the newsletter, pending its confirmation.
    """
    cart = get_request_cart(request)
    form = CheckoutForm(request.POST)
    if cart is None:
        return _resume(request, form=form)
    if not form.is_valid():
        response = _render(request, form=form, partial="form")
        track(
            response, Event.CHECKOUT_FAILED, reason="form", fields=sorted(form.errors)
        )
        return response
    try:
        set_checkout_details(
            cart=cart,
            email=form.cleaned_data["email"],
            shipping_address=form.delivery_address(),
            billing_address=form.invoice_address(),
            customer_note=form.cleaned_data["customer_note"],
        )
        order = place_order(cart=cart)
    except Cart.DoesNotExist:
        return _resume(request, form=form)
    except BusinessError as exc:
        logger.info("Order of cart %s refused: %s", cart.pk, exc.code)
        response = _render(
            request,
            form=form,
            error=_error_text(exc),
            is_changed=True,
            partial="form",
        )
        track(response, Event.CHECKOUT_FAILED, reason=exc.code)
        return response
    request.session[ORDER_SESSION_KEY] = str(order.token)
    _keep_extras(request, order=order, wants_news=form.cleaned_data["wants_news"])
    try:
        payment = start_payment(
            order=order,
            success_url=_absolute_url("checkout:thank-you", order.token),
            cancel_url=_absolute_url("checkout:checkout"),
        )
    except PaymentUnavailableError as exc:
        _reopen(request, order=order)
        response = _render(
            request,
            form=form,
            error=exc.messages[0],
            is_changed=True,
            partial="form",
        )
        track(response, Event.CHECKOUT_FAILED, reason=exc.code)
        return response
    queue_order_placed(order=order)
    return redirect_page(request, payment.checkout_url)


def _keep_extras(request: HttpRequest, *, order: Order, wants_news: bool) -> None:
    """Sign the order's address up for news if asked, and remember its visitor.

    Neither is needed to pay, so a failure of one is logged and the order goes on
    to its payment page.
    """
    try:
        if wants_news:
            subscribe(email=order.email)
    except Exception:
        logger.exception("Newsletter sign-up of order %s failed", order.pk)
    try:
        remember_order_visitor(
            order=order,
            distinct_id=request.headers.get("X-PostHog-Distinct-Id", ""),
            session_id=request.headers.get("X-PostHog-Session-Id", ""),
            person=read_visitor(request),
            campaign=get_campaign(request),
        )
    except Exception:
        logger.exception("Visitor of order %s was not remembered", order.pk)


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
        return _render(request, form=form, partial="form")
    return redirect_page(request, payment.checkout_url)


def _waiting_order(request: HttpRequest) -> Order | None:
    """Return the order this visitor placed and has not paid yet, if any.

    A canceled unpaid order is returned too, so a visitor who comes back after the
    unpaid-order sweep gets its cart back. The session forgets an order that is
    paid or gone.
    """
    token = request.session.get(ORDER_SESSION_KEY)
    if token is None:
        return None
    order = Order.objects.filter(
        token=token,
        status__in=(Order.Status.UNCONFIRMED, Order.Status.CANCELED),
        payment_status=Order.PaymentStatus.UNPAID,
    ).first()
    if order is None:
        del request.session[ORDER_SESSION_KEY]
    return order


def _settled_status(*, order: Order) -> str | None:
    """Close the order's payment page; return its status if the customer paid on it.

    Returns:
        The payment's status when it is one of SETTLED_STATUSES, else None: the
        page is closed for good and the order can be given up.

    Raises:
        PaymentUnavailableError: when the provider cannot be reached, or leaves
            the page open, where the customer could still pay on it; the order
            must be left as it is.
    """
    payment = Payment.objects.filter(order=order).order_by("-pk").first()
    if payment is None:
        return None
    status = cancel_payment(payment=payment).status
    if status == Payment.Status.PENDING:
        logger.warning("Payment %s is still open after closing it", payment.token)
        raise PaymentUnavailableError()
    return status if status in SETTLED_STATUSES else None


def _payment_state(*, order: Order) -> str:
    """Return what the thank-you page says about the order's payment.

    PAYMENT_CONFIRMED once paid, a partial refund included; PAYMENT_REFUNDED when
    the money went back; PAYMENT_MISMATCH when its latest payment brought a sum
    other than the total, for a person to settle; else PAYMENT_CONFIRMING, while
    the page waits for the payment.
    """
    if order.payment_status in CONFIRMED_STATUSES:
        return PAYMENT_CONFIRMED
    if order.payment_status == Order.PaymentStatus.REFUNDED:
        return PAYMENT_REFUNDED
    latest = (
        Payment.objects.filter(order=order)
        .order_by("-pk")
        .values_list("status", flat=True)
        .first()
    )
    if latest in REFUND_STATUSES:
        return PAYMENT_REFUNDED
    if latest == Payment.Status.PARTIALLY_PAID:
        return PAYMENT_MISMATCH
    return PAYMENT_CONFIRMING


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
    discount_error: str = "",
    is_changed: bool = False,
    is_opening: bool = False,
    partial: str = "refresh",
) -> HttpResponse:
    """Render the checkout page, or the part of it htmx asked for.

    Args:
        request: The current request.
        form: Posted form to show again with its errors; None for a fresh form
            filled from the cart or the signed-in user, else with the country the
            visitor most likely wants delivery to.
        country: Delivery country to quote for; read from the form when empty.
            It is remembered for the quotes on the product pages and the cart.
        notice: Name of a notice to show above the form.
        error: Message about an order that could not be placed.
        discount_error: Why the discount code just posted was refused.
        is_changed: Tell the page the cart may differ from what it shows,
            through the cart:change event.
        is_opening: The visitor is opening the checkout, which is reported to
            PostHog and the ad platforms when the cart has pieces; the ad event's
            id stays the same until the cart's contents change, so a reload
            counts once.
        partial: Part of the page an htmx request gets: "refresh" for the order
            summary and what depends on it, "form" for the posted checkout form.
    """
    cart = get_request_cart(request)
    if form is None:
        user = request.user if request.user.is_authenticated else None
        initial = initial_details(cart=cart, user=user)
        initial["shipping_country"] = initial.get(
            "shipping_country"
        ) or get_visitor_country(request)
        form = CheckoutForm(initial=initial)
    summary = get_cart_summary(cart=cart)
    country = country or form["shipping_country"].value() or ""
    remember_visitor_country(request, country)
    totals = None
    if summary.lines and country in COUNTRIES:
        totals = get_cart_totals(summary=summary, country=country)
    problem = totals.shipping.problem if totals else None
    delivery = estimate_shipping(quote=totals.shipping) if totals else None
    context = {
        "form": form,
        "cart_summary": summary,
        "countries": COUNTRIES.items(),
        "country_name": COUNTRIES.get(country, ""),
        "totals": totals,
        "delivery": delivery,
        "total": totals.total if totals else summary.discounted_subtotal,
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
        "discount_error": discount_error,
    }
    if is_opening and summary.lines:
        items = _cart_items(summary=summary)
        context["conversion"] = page_conversion(
            request,
            Conversion.INITIATE_CHECKOUT,
            items=items,
            value=summary.discounted_subtotal,
            event_id=_checkout_event_id(cart=cart, items=items),
        )
        context["analytics_events"] = page_events(
            Event.CHECKOUT_STARTED,
            value=float(summary.discounted_subtotal),
            currency=settings.STORE_CURRENCY,
            pieces=sum(item.quantity for item in items),
        )
    response = render_page(
        request, "checkout/pages/checkout.html", context, partial=partial
    )
    if is_changed and wants_fragment(request):
        add_trigger(response, "cart:change")
    return response


def _cart_items(*, summary: CartSummary) -> list[Item]:
    """Describe a cart's lines for an event of the ad platforms."""
    return [
        Item(
            sku=priced.line.variant.sku,
            name=priced.line.variant.product.name,
            quantity=priced.line.quantity,
            price=priced.unit_price,
        )
        for priced in summary.lines
    ]


def _checkout_event_id(*, cart: Cart | None, items: list[Item]) -> str:
    """Return an id for the cart's InitiateCheckout, the same while it is unchanged."""
    contents = ",".join(sorted(f"{item.sku}x{item.quantity}" for item in items))
    token = cart.token if cart is not None else ""
    return uuid5(NAMESPACE_URL, f"initiate_checkout:{token}:{contents}").hex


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
