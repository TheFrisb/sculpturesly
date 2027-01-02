import logging
from typing import Any
from uuid import UUID

from django.core.exceptions import BadRequest
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.functional import SimpleLazyObject
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import Address
from analytics.events import Event, page_events
from cart.exceptions import ProductUnavailableError, QuantityUnavailableError
from cart.models import CartLine
from cart.selectors import get_cart_summary, get_cart_totals, price_cart_lines
from cart.services import add_to_cart
from cart.session import get_or_create_request_cart, get_request_cart
from checkout.forms import QuoteEmailForm, QuotePieceForm, QuoteRequestForm
from common.countries import EU_COUNTRIES, country_name
from common.exceptions import BusinessError
from common.htmx import redirect_page, render_page
from common.money import ZERO
from common.turnstile import human_required
from payments.exceptions import PaymentUnavailableError
from payments.services import close_order_payment
from quotes.models import Quote
from quotes.selectors import (
    QuoteState,
    get_cart_offer,
    get_due_day,
    get_quote_detail,
)
from quotes.services import (
    close_quote,
    correct_quote_email,
    release_quote_order,
    repeat_quote,
    request_quote,
    take_pieces_back,
)
from quotes.session import (
    get_request_user,
    is_own_quote,
    remember_quote,
)
from shipping.selectors import estimate_shipping
from shipping.session import get_visitor_country, remember_visitor_country
from suppliers.selectors import list_first_in_stock

logger = logging.getLogger(__name__)

WHOLE_CART = "all"
SUGGESTION_LIMIT = 4
NEW_PARAMETER = "sent"
UNPAID_PARAMETER = "unpaid"
SOLD_ERROR = (
    "Some pieces are no longer available in that number. Change your cart to continue."
)
UNCHECKED_ERROR = "We couldn't check the payment just now. Try again in a moment."


@require_POST
def quote_add(request: HttpRequest) -> HttpResponse:
    """Put the posted piece in the cart, unless it is there, and open the request.

    A piece that cannot be added is left out, and the request says what the cart holds.

    Raises:
        BadRequest: when the posted variant is malformed.
    """
    form = QuotePieceForm(request.POST)
    if not form.is_valid():
        raise BadRequest("Malformed quote form")
    cart = get_or_create_request_cart(request)
    variant = form.cleaned_data["variant"]
    if not CartLine.objects.filter(cart=cart, variant=variant).exists():
        try:
            add_to_cart(cart=cart, variant=variant)
        except BusinessError as exc:
            logger.info("Variant %s not added for a quote: %s", variant.pk, exc.code)
    return redirect("checkout:quote-request")


@never_cache
@require_http_methods(["GET", "POST"])
@human_required
def quote_request(request: HttpRequest) -> HttpResponse:
    """Render the request for a delivery price, or send the posted one.

    It covers the pieces the checkout has no delivery price for, or with ?pieces=all
    the whole cart. When parcels turn out to carry all of them to the chosen country,
    the page gives the delivery price and leads to the checkout instead. A sent
    request moves the pieces out of the cart and redirects to its own page.
    """
    is_whole_cart = (request.POST or request.GET).get("pieces") == WHOLE_CART
    if request.method == "GET":
        return _render_request(request, is_whole_cart=is_whole_cart)
    cart = get_request_cart(request)
    form = QuoteRequestForm(request.POST)
    if cart is None or not form.is_valid():
        return _render_request(request, is_whole_cart=is_whole_cart, form=form)
    details = dict(form.cleaned_data)
    del details["for_company"]
    try:
        quote = request_quote(
            cart=cart,
            is_whole_cart=is_whole_cart,
            user=get_request_user(request),
            **details,
        )
    except BusinessError as exc:
        is_sold = isinstance(exc, (ProductUnavailableError, QuantityUnavailableError))
        return _render_request(
            request,
            is_whole_cart=is_whole_cart,
            form=form,
            error=SOLD_ERROR if is_sold else exc.messages[0],
        )
    remember_quote(request, quote=quote)
    remember_visitor_country(request, quote.country)
    url = reverse("checkout:quote", args=[quote.token])
    return redirect_page(request, f"{url}?{NEW_PARAMETER}=1")


@never_cache
@require_http_methods(["GET", "POST"])
def quote(request: HttpRequest, token: UUID) -> HttpResponse:
    """Render the page of a quote, or take the step the posted action names.

    Whoever has the link may read the pieces, the prices, the company and the
    postcode, and accept or close the quote. The email address and the note are shown
    to the visitor who asked only. A step that no longer fits changes nothing, and
    the page shows why.
    """
    found = get_object_or_404(Quote, token=token)
    if request.method == "GET":
        return _render_quote(request, quote=found)
    action = QUOTE_ACTIONS.get(request.POST.get("action", ""))
    if action is None:
        raise BadRequest("Unknown quote action")
    try:
        return action(request, quote=found)
    except BusinessError as exc:
        return _render_quote(request, quote=found, error=exc.messages[0])


@never_cache
@require_POST
@human_required
def quote_repeat(request: HttpRequest, token: UUID) -> HttpResponse:
    """Open a closed quote again, or ask for a new price for the same pieces."""
    found = get_object_or_404(Quote, token=token)
    try:
        repeat_quote(quote=found)
    except BusinessError as exc:
        logger.info("Quote %s not repeated: %s", found.pk, exc.code)
    return redirect_page(request, "checkout:quote", found.token)


@never_cache
@require_POST
@human_required
def quote_email(request: HttpRequest, token: UUID) -> HttpResponse:
    """Send the quote to the posted address, for the visitor who asked for it only."""
    found = get_object_or_404(Quote, token=token)
    url = reverse("checkout:quote", args=[found.token])
    if not is_own_quote(request, quote=found):
        return redirect_page(request, url)
    form = QuoteEmailForm(request.POST)
    if not form.is_valid():
        return _render_quote(request, quote=found, email_form=form)
    try:
        correct_quote_email(quote=found, email=form.cleaned_data["email"])
    except BusinessError as exc:
        logger.info("Quote %s kept its address: %s", found.pk, exc.code)
        return redirect_page(request, url)
    return redirect_page(request, f"{url}?{NEW_PARAMETER}=1")


def _close(request: HttpRequest, *, quote: Quote) -> HttpResponse:
    close_quote(quote=quote)
    return redirect("checkout:quote", quote.token)


def _change(request: HttpRequest, *, quote: Quote) -> HttpResponse:
    """Give the pieces back to the visitor's cart and open a new request with them."""
    take_pieces_back(quote=quote, cart=get_or_create_request_cart(request))
    return redirect(f"{reverse('checkout:quote-request')}?pieces={WHOLE_CART}")


def _release(request: HttpRequest, *, quote: Quote) -> HttpResponse:
    """Close a payment that was left unfinished, so the quote can be accepted again."""
    order = get_quote_detail(quote=quote).order
    if order is not None:
        try:
            state = close_order_payment(order=order)
        except PaymentUnavailableError:
            return _render_quote(request, quote=quote, error=UNCHECKED_ERROR)
        if state is None:
            release_quote_order(order=order)
    return redirect("checkout:quote", quote.token)


QUOTE_ACTIONS = {
    "close": _close,
    "change": _change,
    "release": _release,
}


def _render_request(
    request: HttpRequest,
    *,
    is_whole_cart: bool,
    form: QuoteRequestForm | None = None,
    error: str = "",
) -> HttpResponse:
    """Render the request page, or its form or refreshed figures for htmx."""
    cart = get_request_cart(request)
    if form is None:
        form = QuoteRequestForm(initial=_request_details(request))
    country = request.GET.get("country") or form["country"].value() or ""
    if country not in EU_COUNTRIES:
        country = ""
    priced = price_cart_lines(cart=cart)
    offer = get_cart_offer(cart=cart, country=country, priced=priced)
    if not offer.summary.waiting:
        is_whole_cart = True
    summary = get_cart_summary(cart=cart, priced=priced)
    lines = summary.lines if is_whole_cart else offer.summary.waiting
    is_priced_online = (
        is_whole_cart and offer.can_order and not offer.can_ask and bool(country)
    )
    totals = (
        get_cart_totals(summary=summary, country=country) if is_priced_online else None
    )
    context = {
        "cart_offer": SimpleLazyObject(
            lambda: get_cart_offer(
                cart=cart,
                country=get_visitor_country(request),
                leaves_sold_out=True,
                priced=priced,
            )
        ),
        "form": form,
        "countries": EU_COUNTRIES.items(),
        "country": country_name(country),
        "lines": lines,
        "subtotal": sum((line.total for line in lines), ZERO),
        "others": [] if is_whole_cart else offer.summary.lines,
        "is_whole_cart": is_whole_cart,
        "is_short": any(line.shortage for line in lines),
        "totals": totals,
        "delivery": estimate_shipping(quote=totals.shipping) if totals else None,
        "due": get_due_day(),
        "error": error,
        "request_url": reverse("checkout:quote-request"),
        "whole_url": f"{reverse('checkout:quote-request')}?pieces={WHOLE_CART}",
    }
    return render_page(
        request,
        "checkout/pages/quote_request.html",
        context,
        partial="refresh" if request.method == "GET" else "form",
    )


def _request_details(request: HttpRequest) -> dict[str, Any]:
    """Return the initial data of a request: the account's address, else the country."""
    user = get_request_user(request)
    address = (
        Address.objects.filter(user=user, is_default_shipping=True).first()
        if user
        else None
    )
    chosen = get_visitor_country(request)
    details: dict[str, Any] = {"email": user.email if user else "", "country": chosen}
    if address is None:
        return details
    if address.country in ("", chosen) or not chosen:
        details |= {"country": address.country, "postal_code": address.postal_code}
    if address.company:
        details |= {
            "for_company": True,
            "company": address.company,
            "vat_number": address.vat_number,
        }
    return details


def _render_quote(
    request: HttpRequest,
    *,
    quote: Quote,
    error: str = "",
    email_form: QuoteEmailForm | None = None,
) -> HttpResponse:
    """Render the page of a quote as it stands now."""
    quote.refresh_from_db()
    detail = get_quote_detail(quote=quote)
    is_new = NEW_PARAMETER in request.GET
    is_unpaid = UNPAID_PARAMETER in request.GET and detail.state == QuoteState.PRICED
    is_own = is_own_quote(request, quote=quote)
    context = {
        "quote": quote,
        "detail": detail,
        "state": detail.state,
        "is_own": is_own,
        "is_new": is_new,
        "is_unpaid": is_unpaid,
        "error": error,
        "email_form": email_form or QuoteEmailForm(initial={"email": quote.email}),
        "suggestions": (
            list_first_in_stock(limit=SUGGESTION_LIMIT)
            if detail.state == QuoteState.REFUSED
            else []
        ),
    }
    if is_new and is_own and detail.state == QuoteState.REQUESTED:
        context["analytics_events"] = page_events(
            Event.QUOTE_REQUESTED,
            pieces=sum(line.line.quantity for line in detail.lines),
            value=float(detail.subtotal),
        )
    return render_page(request, "checkout/pages/quote.html", context, partial="email")
