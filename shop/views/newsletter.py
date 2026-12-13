from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import User
from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from catalog.models import ProductVariant
from common.htmx import fragment_target, wants_fragment
from discounts.services import issue_welcome_voucher
from newsletter.exceptions import (
    StockAlertLimitError,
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
from suppliers.selectors import get_available_quantities

PAGE_TEMPLATE = "shop/pages/newsletter.html"
FORM_PARTIALS = {
    "form#newsletter-home": "home",
    "form#newsletter-footer": "footer",
}


@require_POST
def newsletter(request: HttpRequest) -> HttpResponse:
    """Sign the posted address up for the newsletter and say what happens next.

    htmx gets the inside of the form that posted, on the home page or in the
    footer, in a 200 even when the address is malformed, because htmx swaps no
    error; a plain post gets the newsletter page.
    """
    form = NewsletterForm(request.POST)
    is_sent = form.is_valid()
    if is_sent:
        subscribe(email=form.cleaned_data["email"])
    context = {"newsletter_form": form, "newsletter_sent": is_sent}
    partial = FORM_PARTIALS.get(fragment_target(request))
    if partial is None:
        context["state"] = "sent" if is_sent else "malformed"
        return render(request, PAGE_TEMPLATE, context)
    response = render(request, f"shop/partials/newsletter.html#{partial}", context)
    if is_sent:
        track(response, Event.NEWSLETTER_SUBSCRIBED, placement=partial)
        track_conversion(
            request, response, Conversion.LEAD, email=form.cleaned_data["email"]
        )
    return response


@require_http_methods(["GET", "POST"])
@never_cache
def newsletter_confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Ask to confirm the sign-up a confirmation link points to, and confirm it.

    The question is a GET and the confirmation a POST, because mail scanners open
    the links in an email and must not sign anyone up. A new subscriber is
    emailed a welcome code, once per address.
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
def stock_alert(request: HttpRequest) -> HttpResponse:
    """Ask for an email when the posted sold-out variant is back.

    htmx gets the product page's alert form again, saying what happens next, in
    a 200 even when the address is malformed; a plain post gets the newsletter
    page. Only a published variant that is sold out takes an alert; one that came
    back meanwhile is answered as such. The signed-in customer's own verified
    address needs no confirmation; any other address is answered alike, so the
    reply tells nothing about it, unless it had its links for the hour.
    """
    form = StockAlertForm(request.POST)
    is_valid = form.is_valid()
    variant_id = form.cleaned_data.get("variant")
    variant = _sold_out_variant(variant_id=variant_id)
    state = "malformed"
    if is_valid and variant is None:
        state = "alert_closed"
    elif is_valid and variant is not None:
        email = form.cleaned_data["email"]
        user = request.user
        is_owner = (
            isinstance(user, User)
            and user.email_verified_at is not None
            and user.email.lower() == email.strip().lower()
        )
        try:
            alert = request_stock_alert(
                email=email, variant_id=variant.pk, is_owner=is_owner
            )
        except StockAlertLimitError:
            state = "alert_limited"
        else:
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


def _sold_out_variant(*, variant_id: int | None) -> ProductVariant | None:
    """Return the published variant with that id if it is sold out, else None."""
    if variant_id is None:
        return None
    variant = (
        ProductVariant.objects.filter(pk=variant_id, product__is_published=True)
        .select_related("product__product_type")
        .first()
    )
    if variant is None or get_available_quantities(variants=[variant])[variant.pk] != 0:
        return None
    return variant


@require_http_methods(["GET", "POST"])
@never_cache
def stock_alert_confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Ask to confirm the alert a confirmation link points to, and confirm it.

    The question is a GET and the confirmation a POST, because mail scanners open
    the links in an email.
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
    """Ask whether to leave the newsletter, and take the address off when confirmed.

    The question is a GET and the removal a POST, because mail scanners open the
    links in an email and must not unsubscribe anyone. A link whose address is
    already gone says so.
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
