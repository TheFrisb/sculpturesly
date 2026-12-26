from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts.selectors import owns_email
from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import split_url, track_conversion
from common.htmx import fragment_target, wants_fragment
from common.turnstile import human_required
from discounts.services import issue_welcome_voucher
from newsletter.exceptions import (
    StockAlertLinkInvalidError,
    SubscriptionLinkInvalidError,
)
from newsletter.models import Subscriber
from newsletter.services import (
    confirm_stock_alert,
    confirm_subscription,
    request_stock_alert,
    subscribe,
    unsubscribe,
)
from shop.forms import NewsletterForm, StockAlertForm
from suppliers.selectors import get_sold_out_variant

PAGE_TEMPLATE = "shop/pages/newsletter.html"
FORM_TARGET = "form#newsletter"
FORM_TEMPLATE = "shop/partials/newsletter.html#form"
OTHER_PLACEMENT = "footer"
PLACEMENTS = {
    "shop:home": "home",
    "blog:post": "story",
    "blog:index": "journal",
    "blog:topic": "journal",
    "blog:how": "journal",
}


@require_http_methods(["GET", "POST"])
@human_required
def newsletter(request: HttpRequest) -> HttpResponse:
    """Subscribe the posted address to the newsletter, pending its confirmation.

    htmx receives the content of the form that posted, with status 200 even when the
    address is malformed, because htmx does not swap errors. A plain post receives the
    newsletter page. On GET htmx receives the empty form, to sign up another address.
    """
    if request.method == "GET":
        if not wants_fragment(request):
            return redirect("shop:home")
        return render(request, FORM_TEMPLATE, {"newsletter_again": True})
    form = NewsletterForm(request.POST)
    is_sent = form.is_valid()
    if is_sent:
        subscribe(email=form.cleaned_data["email"])
    context = {"newsletter_form": form, "newsletter_sent": is_sent}
    if fragment_target(request) != FORM_TARGET:
        context["state"] = "sent" if is_sent else "malformed"
        return render(request, PAGE_TEMPLATE, context)
    response = render(request, FORM_TEMPLATE, context)
    if is_sent:
        track(
            response,
            Event.NEWSLETTER_SUBSCRIBED,
            placement=_read_placement(request),
        )
        track_conversion(
            request, response, Conversion.LEAD, email=form.cleaned_data["email"]
        )
    return response


def _read_placement(request: HttpRequest) -> str:
    """Return the kind of page the form that posted stands on, for the statistics."""
    path = split_url(request.headers.get("HX-Current-URL", "")).path
    try:
        page = resolve(path).view_name
    except Resolver404:
        return OTHER_PLACEMENT
    return PLACEMENTS.get(page, OTHER_PLACEMENT)


@require_http_methods(["GET", "POST"])
@never_cache
def newsletter_confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Render the sign-up confirmation page, or confirm the sign-up on POST.

    A GET changes nothing because mail scanners open links. Confirming emails a welcome
    code, at most once per address.
    """
    if request.method == "GET":
        return render(request, PAGE_TEMPLATE, {"state": "confirm"})
    try:
        subscriber = confirm_subscription(token=token)
    except SubscriptionLinkInvalidError:
        return render(request, PAGE_TEMPLATE, {"state": "invalid"})
    voucher = issue_welcome_voucher(email=subscriber.email)
    return render(request, PAGE_TEMPLATE, {"state": "confirmed", "voucher": voucher})


@require_POST
@human_required
def stock_alert(request: HttpRequest) -> HttpResponse:
    """Request an email for when the posted sold-out variant is available again.

    htmx receives the alert form, with status 200 even when the address is malformed; a
    plain post receives the newsletter page. A variant that is unpublished or in stock
    is refused. The signed-in customer's own verified address needs no confirmation;
    every other address gets the same response, so it reveals nothing about them.
    """
    form = StockAlertForm(request.POST)
    is_valid = form.is_valid()
    variant_id = form.cleaned_data.get("variant")
    variant = get_sold_out_variant(variant_id=variant_id)
    state = "malformed"
    if is_valid and variant is None:
        state = "alert_closed"
    elif is_valid and variant is not None:
        email = form.cleaned_data["email"]
        is_owner = owns_email(user=request.user, email=email)
        alert = request_stock_alert(
            email=email, variant_id=variant.pk, is_owner=is_owner
        )
        confirmed = is_owner and alert.confirmed_at
        state = "alert_confirmed" if confirmed else "alert_sent"
    if not wants_fragment(request):
        return render(request, PAGE_TEMPLATE, {"state": state})
    response = render(
        request,
        "shop/partials/stock_alert.html",
        {
            "variant": variant,
            "variant_id": variant_id,
            "alert_state": state,
            "alert_form": form,
        },
    )
    if state in ("alert_sent", "alert_confirmed") and variant is not None:
        track(response, Event.STOCK_ALERT_REQUESTED, sku=variant.sku)
    return response


@require_http_methods(["GET", "POST"])
@never_cache
def stock_alert_confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Render the stock alert confirmation page, or confirm the alert on POST.

    A GET changes nothing because mail scanners open links.
    """
    if request.method == "GET":
        return render(request, PAGE_TEMPLATE, {"state": "alert_confirm"})
    try:
        alert = confirm_stock_alert(token=token)
    except StockAlertLinkInvalidError:
        return render(request, PAGE_TEMPLATE, {"state": "alert_invalid"})
    return render(
        request,
        PAGE_TEMPLATE,
        {"state": "alert_confirmed", "product": alert.variant.product},
    )


@require_http_methods(["GET", "POST"])
@never_cache
def newsletter_unsubscribe(request: HttpRequest, token: str) -> HttpResponse:
    """Render the unsubscribe page, or delete the subscriber on POST.

    A GET changes nothing because mail scanners open links. An unknown token renders
    the unsubscribed state.
    """
    if request.method == "POST":
        unsubscribe(token=token)
        return redirect("shop:newsletter-unsubscribe", token=token)
    subscriber = Subscriber.objects.filter(token=token).first()
    return render(
        request,
        PAGE_TEMPLATE,
        {
            "state": "unsubscribe" if subscriber else "unsubscribed",
            "subscriber": subscriber,
        },
    )
