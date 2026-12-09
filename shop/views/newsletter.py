from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from common.htmx import fragment_target
from newsletter.exceptions import SubscriptionLinkInvalidError
from newsletter.models import Subscriber
from newsletter.services import confirm_subscription, subscribe, unsubscribe
from shop.forms import NewsletterForm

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
    the links in an email and must not sign anyone up.
    """
    if request.method == "GET":
        return render(request, PAGE_TEMPLATE, {"state": "confirm"})
    state = "confirmed"
    try:
        confirm_subscription(token=token)
    except SubscriptionLinkInvalidError:
        state = "invalid"
    return render(request, PAGE_TEMPLATE, {"state": state})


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
