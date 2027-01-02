import logging
from collections.abc import Sequence
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.exceptions import EmailTakenError
from accounts.models import User
from accounts.services import register_user
from analytics.campaigns import get_campaign
from analytics.conversions import Conversion, Item
from analytics.events import Event, page_events, track
from analytics.pixels import (
    page_conversion,
    piece,
    read_visitor,
    track_conversion,
)
from analytics.services import queue_order_placed, remember_order_visitor
from cart.exceptions import (
    CartGoneError,
    ProductUnavailableError,
    QuantityUnavailableError,
)
from cart.models import Cart
from cart.selectors import (
    CartSummary,
    CartSummaryLine,
    get_cart_summary,
    get_cart_totals,
    price_cart_lines,
)
from cart.services import set_checkout_details, set_discount_code
from cart.session import adopt_guest_cart, get_request_cart
from checkout.forms import (
    CheckoutForm,
    DiscountForm,
    OrderAccountForm,
    initial_details,
)
from common.countries import COUNTRIES, EU_COUNTRIES
from common.emails import normalize_email
from common.exceptions import BusinessError
from common.htmx import add_trigger, redirect_page, render_page, wants_fragment
from common.money import from_minor_units, to_minor_units
from common.seo import absolute_url
from newsletter.services import subscribe
from orders.exceptions import DeliveryUnavailableError, OrderCanceledError
from orders.models import Order
from orders.selectors import OrderDetail, get_order_detail
from orders.services import place_order, reopen_checkout
from orders.templatetags.orders import order_path
from payments.exceptions import PaymentAmountChangedError, PaymentUnavailableError
from payments.models import Payment
from payments.providers.base import PaymentForm
from payments.selectors import (
    PaymentState,
    get_latest_payment,
    get_order_payment_state,
    get_payment_form,
)
from payments.services import (
    close_order_payment,
    pay_order,
    pending_approval,
    start_payment,
    sync_order_payment,
)
from quotes.exceptions import (
    QuoteBeingPaidError,
    QuoteClosedError,
    QuoteExpiredError,
)
from quotes.models import Quote
from quotes.selectors import get_cart_offer
from quotes.services import open_quote_cart, order_quote, release_quote_order
from quotes.session import get_request_user, is_own_quote
from shipping.selectors import HANDLING_DAYS, estimate_shipping
from shipping.session import get_visitor_country, remember_visitor_country
from suppliers.selectors import list_first_in_stock

logger = logging.getLogger(__name__)

ORDER_SESSION_KEY = "checkout_order"
NEWS_SESSION_KEY = "checkout_news"
QUOTE_ORDER_SESSION_KEY = "checkout_quote_order"
SYNC_SESSION_KEY = "checkout_synced_at"
POLL_SYNC_SECONDS = 30
PAYMENT_ACTION_EVENT = "payment:action"
PROVIDER_RETURN_PARAMETERS = ("payment_intent", "payment_intent_client_secret")
UNREACHABLE_ERROR = (
    "We couldn't take your payment just now. Nothing has been charged. "
    "Try again in a moment."
)
SUGGESTION_LIMIT = 4
NAME_LENGTH = 150
WAITING_STATUSES = (Order.Status.UNCONFIRMED, Order.Status.CANCELED)
PAYMENT_FIELDS = {"confirmation_token", "payment_amount"}
APPROVAL_PARAMETER = "approval"
APPROVAL_FAILED = "failed"
UNPAID_NOTICE = "unpaid"
LATE_PAYMENT_NOTICE = "late_payment"
MISMATCH_NOTICE = "payment_mismatch"
REFUNDED_NOTICE = "payment_refunded"
UNAVAILABLE_ERROR = (
    "Some pieces in your cart are no longer available in that number. "
    "Adjust your cart to continue."
)
SOLD_QUOTE_ERROR = (
    "A piece of this quote sold out since. Go back to the quote to see which."
)
UNDELIVERABLE_ERROR = "Your cart can't be delivered to this address as it is."
UNCHECKED_ERROR = (
    "We couldn't check your payment just now. Reload the page in a moment."
)


@never_cache
@require_http_methods(["GET", "POST"])
def checkout(request: HttpRequest) -> HttpResponse:
    """Render the checkout page, or place the posted order and start its payment.

    A GET first settles the session's order. Paid or being confirmed, it redirects
    to the thank-you page. Unpaid with a payment the customer can still approve with
    their bank, it renders the approval page, unless ?approval=failed says the
    approval failed or was given up. Otherwise the payment is closed and the order
    reopened as a cart; one canceled by the unpaid-order sweep is restored once.
    Late, mismatched or refunded payments render a notice and clear the order from
    the session.

    htmx GETs receive the "refresh" fragment, quoted for ?shipping_country=. Business
    rule errors are rendered with status 200.
    """
    if request.method == "POST":
        return _place(request)
    if wants_fragment(request):
        return _render(request, country=request.GET.get("shipping_country", ""))
    return _open(
        request, gives_up=request.GET.get(APPROVAL_PARAMETER) == APPROVAL_FAILED
    )


@never_cache
@require_http_methods(["GET", "POST"])
def quote_checkout(request: HttpRequest, token: UUID) -> HttpResponse:
    """Render the checkout of a quote, or place its order and start the payment.

    The pieces, their prices, the delivery, the country and the postcode are those of
    the quote, and the visitor's own cart stays as it is. A quote that cannot be
    accepted now redirects to its page, which says why.
    """
    quote = get_object_or_404(Quote, token=token)
    try:
        cart = open_quote_cart(quote=quote)
    except BusinessError:
        return redirect_page(request, "checkout:quote", quote.token)
    quote.refresh_from_db()
    if request.method == "POST":
        return _place(request, quote=quote)
    return _render(
        request, quote=quote, cart=cart, is_opening=not wants_fragment(request)
    )


@require_POST
def cancel(request: HttpRequest) -> HttpResponse:
    """Give up the payment a customer was asked to approve with their bank.

    Redirects to the checkout with ?approval=failed, whose GET closes the payment
    and gives the cart back.
    """
    return redirect(_approval_failed_url())


@require_POST
def discount(request: HttpRequest, token: UUID | None = None) -> HttpResponse:
    """Apply the posted discount code to the cart or the quote; an empty one removes it.

    Renders the checkout's "refresh" fragment for htmx, quoted for the posted
    shipping_country. A refused code is not stored and its reason is rendered.
    """
    quote = None if token is None else get_object_or_404(Quote, token=token)
    if quote is None:
        cart = get_request_cart(request)
    else:
        try:
            cart = open_quote_cart(quote=quote)
        except BusinessError:
            return redirect_page(request, _quote_url(quote=quote))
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
        quote=quote,
        cart=cart,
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
    """Render the thank-you page of the order with the token.

    A full GET syncs the payment with the provider, so the page does not depend on the
    webhook, and redirects to checkout when the order is canceled and unpaid, or its
    payment failed, such as after a bank's page refused it. The provider's own
    parameters on a customer's return from a bank are dropped with a redirect first,
    so the payment's secret is never in a URL that analytics read. The newsletter
    sign-up asked for at checkout is made once the order is paid or its payment is
    processing. An htmx GET polls the stored state, and asks the provider again when
    the session last did POLL_SYNC_SECONDS ago: 204 while the payment is being
    confirmed, HX-Refresh once that changes.

    A POST from a guest creates an account under the order's email with the posted
    password, once the order is confirmed; htmx receives the "account" fragment.
    Before that it redirects to the page's GET.
    """
    order = get_object_or_404(
        Order.objects.select_related("shipping_address", "billing_address"), token=token
    )
    if request.method == "POST":
        if get_order_payment_state(order=order) != PaymentState.CONFIRMED:
            return redirect_page(request, "checkout:thank-you", order.token)
        return _keep_order(request, order=order)
    if wants_fragment(request):
        if _is_confirming(order=order) and _is_sync_due(request):
            sync_order_payment(order=order)
        if _is_confirming(order=order):
            return HttpResponse(status=204)
        response = HttpResponse()
        response["HX-Refresh"] = "true"
        return response
    if any(name in request.GET for name in PROVIDER_RETURN_PARAMETERS):
        return redirect("checkout:thank-you", token=order.token)
    sync_order_payment(order=order)
    state = get_order_payment_state(order=order)
    if state == PaymentState.UNPAID or (
        order.status == Order.Status.CANCELED
        and order.payment_status == Order.PaymentStatus.UNPAID
    ):
        return redirect("checkout:checkout")
    if state == PaymentState.CONFIRMING:
        request.session[SYNC_SESSION_KEY] = timezone.now().timestamp()
    elif request.session.get(ORDER_SESSION_KEY) == str(order.token):
        del request.session[ORDER_SESSION_KEY]
    if _is_charged(order=order, state=state):
        _keep_news(request, order=order)
    return _render_thank_you(request, order=order)


@never_cache
@require_http_methods(["GET", "POST"])
def resume(request: HttpRequest, token: UUID) -> HttpResponse:
    """Return a customer to checkout to pay for an unpaid order.

    A GET, linked from the unpaid-order email, renders a confirmation page because
    mail scanners open links and the cart can be restored only once. A POST stores the
    order in the session and redirects to checkout, which reopens it.

    Raises:
        Http404: when no order has the token, or it belongs to another account; a
            signed-out GET is redirected to sign-in instead.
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
    """Create an account under the order's email, unless it already has one."""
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
    """Render the thank-you page, or its "account" fragment for htmx.

    The account panel, which tells whether the order's email has an account, is
    rendered for a guest only once the order is confirmed.

    Args:
        order: Order with its shipping address loaded.
        account_form: Bound form to render with its errors; None for an empty one.
    """
    state = get_order_payment_state(order=order)
    shows_account = (
        state == PaymentState.CONFIRMED and not request.user.is_authenticated
    )
    context: dict[str, Any] = {
        "order": order,
        "is_own": request.user.is_authenticated and order.user_id == request.user.pk,
        "shows_account": shows_account,
        "order_account": (
            User.objects.filter(email=normalize_email(order.email)).first()
            if shows_account
            else None
        ),
        "account_form": account_form or OrderAccountForm(),
    }
    if not wants_fragment(request):
        detail = get_order_detail(order=order)
        ordered = [line.variant.product_id for line in detail.lines if line.variant]
        context |= {
            "detail": detail,
            "quote_days": _quote_days(detail=detail),
            "is_paid": state == PaymentState.CONFIRMED,
            "is_refunded": state == PaymentState.REFUNDED,
            "is_mismatch": state == PaymentState.MISMATCH,
            "is_confirming": state == PaymentState.CONFIRMING,
            "piece_names": [line.product_name for line in detail.lines],
            "suggestions": list_first_in_stock(
                limit=SUGGESTION_LIMIT, excluded=ordered
            ),
        }
    return render_page(
        request, "checkout/pages/thank_you.html", context, partial="account"
    )


def _quote_days(*, detail: OrderDetail) -> str:
    """Return the working days from payment to delivery that a quote agreed on."""
    if not detail.is_agreed:
        return ""
    return (
        f"{HANDLING_DAYS[0] + (detail.min_delivery_days or 0)} to "
        f"{HANDLING_DAYS[1] + (detail.max_delivery_days or 0)}"
    )


def _place(request: HttpRequest, *, quote: Quote | None = None) -> HttpResponse:
    """Place the posted order, that of the cart or of a quote, and start its payment.

    While the session's earlier order is still unpaid, nothing is placed: the browser
    is sent to the checkout page, whose GET settles that order first.

    With a hosted provider, redirects to its payment page; a repeated submit for an
    ordered cart redirects to the page already open, and the order is reopened as a
    cart if the provider cannot open one. With the payment form on the page, a total
    other than the one shown is refused before anything is placed, and the order is
    charged at once: see _pay.
    """
    cart = get_request_cart(request) if quote is None else quote.cart
    payment_form = get_payment_form()
    is_on_page = payment_form is not None
    form = CheckoutForm(_posted_details(request, quote=quote), takes_payment=is_on_page)
    earlier = _session_order(request)
    if cart is None:
        return _resume(request, form=form, order=earlier, is_on_page=is_on_page)
    if earlier is not None and _is_waiting(order=earlier):
        return redirect_page(request, "checkout:checkout")
    if not form.is_valid():
        untokened = form.errors.get("confirmation_token")
        response = _render(
            request,
            quote=quote,
            form=form,
            payment_error=str(untokened[0]) if untokened else "",
            partial="form",
        )
        if set(form.errors) <= PAYMENT_FIELDS:
            track(response, Event.CHECKOUT_FAILED, reason="payment_form")
        else:
            track(
                response,
                Event.CHECKOUT_FAILED,
                reason="form",
                fields=sorted(form.errors),
            )
        return response
    amount = form.cleaned_data["payment_amount"]
    if is_on_page and not _is_shown_total(cart=cart, form=form, amount=amount):
        changed = PaymentAmountChangedError()
        logger.info("Order of cart %s refused: %s", cart.pk, changed.code)
        return _refuse(
            request,
            quote=quote,
            form=form,
            reason=changed.code,
            payment_error=changed.messages[0],
        )
    details = {
        "email": form.cleaned_data["email"],
        "shipping_address": form.delivery_address(),
        "billing_address": form.invoice_address(),
        "customer_note": form.cleaned_data["customer_note"],
    }
    try:
        if quote is None:
            set_checkout_details(cart=cart, **details)
            order = place_order(cart=cart)
        else:
            order = order_quote(quote=quote, user=get_request_user(request), **details)
    except (QuoteBeingPaidError, QuoteClosedError, QuoteExpiredError) as exc:
        logger.info("Order of cart %s refused: %s", cart.pk, exc.code)
        return redirect_page(request, _quote_url(quote=quote))
    except CartGoneError:
        return _resume(request, form=form, order=earlier, is_on_page=is_on_page)
    except BusinessError as exc:
        logger.info("Order of cart %s refused: %s", cart.pk, exc.code)
        return _refuse(
            request,
            quote=quote,
            form=form,
            reason=exc.code,
            error=_error_text(exc, quote=quote),
        )
    request.session[ORDER_SESSION_KEY] = str(order.token)
    request.session.pop(NEWS_SESSION_KEY, None)
    if form.cleaned_data["wants_news"]:
        request.session[NEWS_SESSION_KEY] = str(order.token)
    request.session.save()
    _keep_visitor(request, order=order)
    if is_on_page:
        return _pay(
            request,
            quote=quote,
            form=form,
            order=order,
            confirmation=form.cleaned_data["confirmation_token"],
            amount=amount,
        )
    try:
        payment = start_payment(
            order=order,
            success_url=absolute_url(reverse("checkout:thank-you", args=[order.token])),
            cancel_url=absolute_url(reverse("checkout:checkout")),
        )
    except PaymentUnavailableError as exc:
        _reopen(request, order=order)
        return _refuse(
            request, quote=quote, form=form, reason=exc.code, error=exc.messages[0]
        )
    queue_order_placed(order=order)
    return redirect_page(request, payment.checkout_url)


def _refuse(
    request: HttpRequest,
    *,
    quote: Quote | None,
    form: CheckoutForm,
    reason: str,
    error: str = "",
    payment_error: str = "",
) -> HttpResponse:
    """Render the posted form with why it was refused, and report the refusal.

    Args:
        reason: Code of the refusal, for PostHog.
        error: Why the order could not be placed.
        payment_error: Why the payment was refused, shown beside the payment form.
    """
    response = _render(
        request,
        quote=quote,
        form=form,
        error=error,
        payment_error=payment_error,
        is_changed=True,
        partial="form",
    )
    track(response, Event.CHECKOUT_FAILED, reason=reason)
    return response


def _is_shown_total(*, cart: Cart, form: CheckoutForm, amount: int) -> bool:
    """Return whether the cart's total is still amount, which is in minor units.

    An empty cart passes, so that place_order refuses it with its own reason;
    pay_order checks the placed order's total once more.
    """
    summary = get_cart_summary(cart=cart, is_orderable=True)
    if not summary.lines:
        return True
    totals = get_cart_totals(
        summary=summary, country=form.cleaned_data["shipping_country"]
    )
    return to_minor_units(totals.total) == amount


def _pay(
    request: HttpRequest,
    *,
    quote: Quote | None,
    form: CheckoutForm,
    order: Order,
    confirmation: str,
    amount: int,
) -> HttpResponse:
    """Charge a placed order with the payment details entered on the page.

    A paid or processing payment redirects to the thank-you page, after the
    newsletter sign-up the customer asked for. One the customer must still approve,
    with their bank or wallet, answers htmx with the payment:action event, carrying
    the secret the provider's script needs and where to go afterwards.

    A refused payment is closed at the provider before the order is reopened as a
    cart and the form rendered with the reason. If it cannot be closed, or turns out
    to be paid, the customer is redirected instead and the order stays as it is.
    """
    thank_you_url = reverse("checkout:thank-you", args=[order.token])
    try:
        attempt = pay_order(
            order=order,
            confirmation=confirmation,
            shown_amount=from_minor_units(amount),
            return_url=absolute_url(thank_you_url),
        )
    except BusinessError as exc:
        try:
            state = close_order_payment(order=order)
        except PaymentUnavailableError:
            queue_order_placed(order=order)
            return redirect_page(request, "checkout:checkout")
        if state is not None:
            queue_order_placed(order=order)
            return redirect_page(request, thank_you_url)
        _reopen(request, order=order)
        return _refuse(
            request,
            quote=quote,
            form=form,
            reason=exc.code,
            payment_error=(
                UNREACHABLE_ERROR
                if isinstance(exc, PaymentUnavailableError)
                else exc.messages[0]
            ),
        )
    queue_order_placed(order=order)
    if not attempt.client_secret:
        _keep_news(request, order=order)
    if not attempt.client_secret or not wants_fragment(request):
        return redirect_page(request, thank_you_url)
    response = HttpResponse()
    response["HX-Reswap"] = "none"
    add_trigger(
        response,
        PAYMENT_ACTION_EVENT,
        {
            "secret": attempt.client_secret,
            "done": thank_you_url,
            "failed": _approval_failed_url(),
        },
    )
    return response


def _keep_visitor(request: HttpRequest, *, order: Order) -> None:
    """Store the attribution of the order's visitor.

    A failure is logged and never blocks the payment.
    """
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


def _keep_news(request: HttpRequest, *, order: Order) -> None:
    """Subscribe the order's email to the newsletter if its checkout asked for it.

    The wish is kept in the session from the moment the order is placed, and acted
    on once: by the caller, when the order is paid or its payment is processing. A
    failure is logged and never blocks the page.
    """
    if request.session.get(NEWS_SESSION_KEY) != str(order.token):
        return
    del request.session[NEWS_SESSION_KEY]
    try:
        subscribe(email=order.email)
    except Exception:
        logger.exception("Newsletter sign-up of order %s failed", order.pk)


def _is_charged(*, order: Order, state: PaymentState) -> bool:
    """Return whether the order is paid or its payment is processing at the bank.

    A payment the customer has yet to approve does not count.
    """
    if state != PaymentState.CONFIRMING:
        return state == PaymentState.CONFIRMED
    payment = get_latest_payment(order=order)
    return payment is not None and payment.status == Payment.Status.PROCESSING


def _is_confirming(*, order: Order) -> bool:
    """Return whether the thank-you page of the order still waits for its payment."""
    return (
        order.status != Order.Status.CANCELED
        and get_order_payment_state(order=order) == PaymentState.CONFIRMING
    )


def _is_sync_due(request: HttpRequest) -> bool:
    """Return whether the session last asked the provider POLL_SYNC_SECONDS ago.

    The time of this check is stored in the session when it is due.
    """
    now = timezone.now().timestamp()
    if now - request.session.get(SYNC_SESSION_KEY, 0) < POLL_SYNC_SECONDS:
        return False
    request.session[SYNC_SESSION_KEY] = now
    return True


def _open(request: HttpRequest, *, gives_up: bool = False) -> HttpResponse:
    """Render the checkout page after settling the session's order, if it has one.

    An order that is paid or on its way redirects to the thank-you page. An unpaid
    one whose payment the customer can still approve with their bank renders the
    approval page and closes nothing, unless gives_up is set. Otherwise its payment
    is closed and the order reopened as a cart, with a notice; that of a quote goes
    back to the quote's page. A cart that holds only pieces without a delivery price
    goes on to asking for one.
    """
    notice = error = ""
    order = _session_order(request)
    if order is not None and not _is_waiting(order=order):
        return redirect("checkout:thank-you", token=order.token)
    if order is not None:
        try:
            secret = None if gives_up else pending_approval(order=order)
            if secret:
                return _render_approval(request, order=order, secret=secret)
            state = close_order_payment(order=order)
            if state is None:
                notice = _reopen(request, order=order)
                if order.quote is not None:
                    url = reverse("checkout:quote", args=[order.quote.token])
                    return redirect(f"{url}?{UNPAID_NOTICE}=1")
            elif state == PaymentState.REFUNDED:
                request.session.pop(ORDER_SESSION_KEY, None)
                notice = REFUNDED_NOTICE
            elif order.status == Order.Status.CANCELED:
                request.session.pop(ORDER_SESSION_KEY, None)
                notice = LATE_PAYMENT_NOTICE
            elif state == PaymentState.MISMATCH:
                request.session.pop(ORDER_SESSION_KEY, None)
                notice = MISMATCH_NOTICE
            else:
                return redirect("checkout:thank-you", token=order.token)
        except PaymentUnavailableError:
            error = UNCHECKED_ERROR
    cart = get_request_cart(request)
    priced = price_cart_lines(cart=cart)
    if not notice and not error and _only_waits(cart=cart, priced=priced):
        return redirect("checkout:quote-request")
    return _render(
        request, cart=cart, priced=priced, notice=notice, error=error, is_opening=True
    )


def _render_approval(
    request: HttpRequest, *, order: Order, secret: str
) -> HttpResponse:
    """Render the page on which a customer finishes approving a payment."""
    payment_form = get_payment_form()
    return render(
        request,
        "checkout/pages/approve.html",
        {
            "order": order,
            "secret": secret,
            "payment": _payment_context(payment_form=payment_form, amount=order.total),
            "done_url": reverse("checkout:thank-you", args=[order.token]),
            "failed_url": _approval_failed_url(),
        },
    )


def _approval_failed_url() -> str:
    """Return where the browser goes when an approval failed or was abandoned.

    The parameter makes the checkout close the payment instead of offering the
    approval again.
    """
    return f"{reverse('checkout:checkout')}?{APPROVAL_PARAMETER}={APPROVAL_FAILED}"


def _resume(
    request: HttpRequest,
    *,
    form: CheckoutForm,
    order: Order | None,
    is_on_page: bool,
) -> HttpResponse:
    """Answer a post without a cart, or whose cart another post just ordered.

    An order that is paid or on its way redirects to its thank-you page. With the
    payment form on the page, the browser is otherwise sent to the checkout page,
    whose GET settles the order waiting for its payment and gives the cart back.
    With a hosted provider, redirects to the payment page still open, or renders the
    form.
    """
    if order is not None and not _is_waiting(order=order):
        return redirect_page(request, "checkout:thank-you", order.token)
    if is_on_page:
        return redirect_page(request, "checkout:checkout")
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


def _session_order(request: HttpRequest) -> Order | None:
    """Return the session's order, or None.

    An order that is missing, or neither waiting for its payment nor paid or on its
    way, is removed from the session.
    """
    token = request.session.get(ORDER_SESSION_KEY)
    if token is None:
        return None
    order = Order.objects.filter(token=token).first()
    if (
        order is not None
        and not _is_waiting(order=order)
        and get_order_payment_state(order=order) == PaymentState.UNPAID
    ):
        order = None
    if order is None:
        del request.session[ORDER_SESSION_KEY]
    return order


def _is_waiting(*, order: Order) -> bool:
    """Return whether the order is unpaid and can still be reopened as a cart.

    Canceled orders are included because the unpaid-order sweep's can be restored.
    """
    return (
        order.payment_status == Order.PaymentStatus.UNPAID
        and order.status in WAITING_STATUSES
    )


def _reopen(request: HttpRequest, *, order: Order) -> str:
    """Restore an unpaid order to the visitor's cart and return the notice to show.

    The order of a quote is given back to the quote instead, whose checkout fills in
    what was typed when it is opened again in this browser.
    """
    request.session.pop(ORDER_SESSION_KEY, None)
    request.session.pop(NEWS_SESSION_KEY, None)
    if order.quote is not None:
        release_quote_order(order=order)
        request.session[QUOTE_ORDER_SESSION_KEY] = str(order.token)
        return UNPAID_NOTICE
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
    quote: Quote | None = None,
    cart: Cart | None = None,
    priced: Sequence[CartSummaryLine] | None = None,
    form: CheckoutForm | None = None,
    country: str = "",
    notice: str = "",
    error: str = "",
    discount_error: str = "",
    payment_error: str = "",
    is_changed: bool = False,
    is_opening: bool = False,
    partial: str = "refresh",
) -> HttpResponse:
    """Render the checkout page, or one of its fragments for htmx.

    Args:
        quote: The quote being accepted; None for the visitor's own cart.
        cart: The cart to show when this request has just read it; None to read it here.
        priced: What price_cart_lines returned for cart; None to read the lines here.
        form: Bound form to render with its errors; None for one prefilled from the
            cart, the signed-in user and the visitor's country.
        country: Delivery country to quote for, read from the form when empty;
            stored in the session.
        notice: Name of the notice to show.
        error: Why the order could not be placed.
        discount_error: Why the posted discount code was refused.
        payment_error: Why the payment was refused, shown beside the payment form.
        is_changed: Trigger cart:change on an htmx response.
        is_opening: Report the start of a checkout to PostHog and the ad platforms
            when the cart has lines. The ad event's id depends on the cart's
            contents, so reloads are deduplicated.
        partial: Fragment for htmx: "refresh" for the order summary and what depends
            on it, "form" for the checkout form.
    """
    if quote is not None:
        country = quote.country
    if cart is None and priced is None:
        cart = (
            get_request_cart(request) if quote is None else open_quote_cart(quote=quote)
        )
    if priced is None:
        priced = price_cart_lines(cart=cart)
    if form is None and quote is not None:
        form = CheckoutForm(initial=_quote_details(request, quote=quote))
    elif form is None:
        initial = initial_details(cart=cart, user=get_request_user(request))
        initial["shipping_country"] = initial.get(
            "shipping_country"
        ) or get_visitor_country(request)
        form = CheckoutForm(initial=initial)
    summary = get_cart_summary(cart=cart, is_orderable=True, priced=priced)
    country = country or form["shipping_country"].value() or ""
    if quote is None:
        remember_visitor_country(request, country)
    totals = None
    if summary.lines and country in COUNTRIES:
        totals = get_cart_totals(summary=summary, country=country)
    problem = totals.shipping.problem if totals else None
    delivery = estimate_shipping(quote=totals.shipping) if totals else None
    total = totals.total if totals else summary.discounted_subtotal
    is_discounted = summary.discount is None or summary.discount.error is None
    can_pay = summary.is_purchasable and problem is None and is_discounted
    context = {
        "form": form,
        "cart_summary": summary,
        "countries": COUNTRIES.items(),
        "country_name": COUNTRIES.get(country, ""),
        "totals": totals,
        "delivery": delivery,
        "total": total,
        "problem": problem,
        "can_ask": problem is not None and country in EU_COUNTRIES,
        "waiting_pieces": [
            priced.line.variant.product.name for priced in summary.waiting
        ],
        "quote": quote,
        "checkout_url": _checkout_url(quote=quote),
        "discount_url": (
            reverse("checkout:discount")
            if quote is None
            else reverse("checkout:quote-discount", args=[quote.token])
        ),
        "can_pay": can_pay,
        "notice": notice,
        "error": error,
        "discount_error": discount_error,
        "payment_error": payment_error,
        "payment": _payment_context(payment_form=get_payment_form(), amount=total),
    }
    if quote is None:
        context["cart_offer"] = SimpleLazyObject(
            lambda: get_cart_offer(
                cart=cart,
                country=get_visitor_country(request),
                leaves_sold_out=True,
                priced=priced,
            )
        )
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


def _checkout_url(*, quote: Quote | None) -> str:
    """Return the address of the checkout of the visitor's cart, or of a quote."""
    if quote is None:
        return reverse("checkout:checkout")
    return reverse("checkout:quote-checkout", args=[quote.token])


def _quote_url(*, quote: Quote | None) -> str:
    """Return the address of a quote's page, or of the checkout without one."""
    if quote is None:
        return reverse("checkout:checkout")
    return reverse("checkout:quote", args=[quote.token])


def _only_waits(*, cart: Cart | None, priced: Sequence[CartSummaryLine]) -> bool:
    """Return whether the cart holds pieces, none of them with a delivery price.

    Args:
        priced: What price_cart_lines returned for cart.
    """
    summary = get_cart_summary(cart=cart, is_orderable=True, priced=priced)
    return bool(summary.waiting) and not summary.lines


def _posted_details(request: HttpRequest, *, quote: Quote | None) -> QueryDict:
    """Return the posted fields, with the country and postcode a quote was made for."""
    if quote is None:
        return request.POST
    posted = request.POST.copy()
    posted["shipping_country"] = quote.country
    posted["shipping_postcode"] = quote.postal_code
    return posted


def _quote_details(request: HttpRequest, *, quote: Quote) -> dict[str, Any]:
    """Return the initial data of a quote's checkout.

    Other people may have the quote's link, so the email is filled in only for the
    visitor who asked, and a name and a street only in the browser that typed them.
    """
    user = get_request_user(request)
    typed = Order.objects.filter(
        token=request.session.get(QUOTE_ORDER_SESSION_KEY), quote=quote
    ).first()
    initial = initial_details(cart=None, user=user)
    if typed is not None:
        initial = initial_details(
            cart=Cart(
                email=typed.email,
                shipping_address=typed.shipping_address,
                billing_address=(
                    None
                    if typed.billing_address_id == typed.shipping_address_id
                    else typed.billing_address
                ),
                customer_note=typed.customer_note,
            ),
            user=user,
        )
    elif initial.get("shipping_postcode") != quote.postal_code:
        initial = {"email": initial["email"], "billing_same": True}
    if not initial["email"] and is_own_quote(request, quote=quote):
        initial["email"] = quote.email
    if quote.company and not initial.get("company"):
        initial |= {
            "for_company": True,
            "company": quote.company,
            "vat_number": quote.vat_number,
        }
    return {
        **initial,
        "shipping_country": quote.country,
        "shipping_postcode": quote.postal_code,
    }


def _payment_context(
    *, payment_form: PaymentForm | None, amount: Decimal
) -> dict[str, Any] | None:
    """Return what the page's payment form is started with; None for a hosted page."""
    if payment_form is None:
        return None
    return {
        "script": payment_form.script,
        "key": payment_form.publishable_key,
        "currency": settings.STORE_CURRENCY.lower(),
        "amount": to_minor_units(amount),
    }


def _cart_items(*, summary: CartSummary) -> list[Item]:
    return [
        piece(priced.line.variant, quantity=priced.line.quantity)
        for priced in summary.lines
    ]


def _checkout_event_id(*, cart: Cart | None, items: list[Item]) -> str:
    """Return an InitiateCheckout event id, stable while the cart is unchanged."""
    contents = ",".join(sorted(f"{item.sku}x{item.quantity}" for item in items))
    token = cart.token if cart is not None else ""
    return uuid5(NAMESPACE_URL, f"initiate_checkout:{token}:{contents}").hex


def _error_text(error: BusinessError, *, quote: Quote | None) -> str:
    """Return the customer-facing text of an order error, without SKUs."""
    if isinstance(error, (ProductUnavailableError, QuantityUnavailableError)):
        return UNAVAILABLE_ERROR if quote is None else SOLD_QUOTE_ERROR
    if isinstance(error, DeliveryUnavailableError):
        return UNDELIVERABLE_ERROR
    return error.messages[0]
