from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from common.htmx import render_page
from common.turnstile import human_required
from mailer.services import send_email
from notifications.services import notify_contact_message
from shop.forms import CONTACT_SUBJECTS, ContactForm


def our_story(request: HttpRequest) -> HttpResponse:
    """Render the Our story page."""
    return render(request, "shop/pages/our_story.html")


def robots(request: HttpRequest) -> HttpResponse:
    """Render robots.txt, which keeps crawlers out of the private pages."""
    return render(
        request,
        "shop/robots.txt",
        {"site_url": settings.SITE_URL},
        content_type="text/plain",
    )


def llms(request: HttpRequest) -> HttpResponse:
    """Render llms.txt, a plain-text guide to the shop for language models."""
    return render(
        request,
        "shop/llms.txt",
        {"site_url": settings.SITE_URL, "currency": settings.STORE_CURRENCY},
        content_type="text/plain; charset=utf-8",
    )


@require_http_methods(["GET", "POST"])
@human_required
def contact(request: HttpRequest) -> HttpResponse:
    """Render the contact page, and email a posted message to the store's inbox.

    ?subject= picks the subject in advance, as the checkout does for a delivery
    quote. A sent message empties the form and shows a confirmation; a malformed
    one is rendered again with its errors.
    """
    is_sent = False
    subject_key = sender = ""
    if request.method == "POST":
        form = ContactForm(request.POST)
        if form.is_valid():
            subject = dict(CONTACT_SUBJECTS)[form.cleaned_data["subject"]]
            send_email(
                to=settings.STORE_INBOX_EMAIL,
                template="shop/emails/contact_message",
                context={**form.cleaned_data, "subject": subject},
            )
            notify_contact_message(
                subject=subject, order_number=form.cleaned_data["order_number"]
            )
            subject_key = form.cleaned_data["subject"]
            sender = form.cleaned_data["email"]
            form = ContactForm()
            is_sent = True
    else:
        form = ContactForm(initial={"subject": request.GET.get("subject", "")})
    context = {"form": form, "is_sent": is_sent}
    response = render_page(request, "shop/pages/contact.html", context, partial="form")
    if is_sent:
        track(response, Event.CONTACT_MESSAGE_SENT, subject=subject_key)
        track_conversion(request, response, Conversion.CONTACT, email=sender)
    return response
