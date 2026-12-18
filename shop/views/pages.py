from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from catalog.models import Category, Product
from catalog.selectors import list_products
from common.htmx import render_page
from common.turnstile import human_required
from content.selectors import list_posts
from mailer.services import send_email
from notifications.services import notify_contact_message
from shop.copy import story
from shop.forms import CONTACT_SUBJECTS, ContactForm
from suppliers.selectors import annotate_sold_out


def our_story(request: HttpRequest) -> HttpResponse:
    """Render the Our story page: the shop as a museum of five rooms.

    Each label on a wall is a listed piece, sold out or not. A piece that is
    unpublished, adult or gone loses its label, and a room loses its link to a
    category that is inactive or a Journal story that is not published.
    """
    halls = [story.ENTRANCE, *story.ROOMS]
    slugs = {
        slug
        for hall in halls
        for slug in (
            *(exhibit["slug"] for exhibit in hall.get("exhibits", [])),
            *hall.get("also", []),
        )
    }
    pieces = {
        piece.slug: piece
        for piece in annotate_sold_out(products=list_products()).filter(slug__in=slugs)
    }
    categories = set(
        Category.objects.filter(
            is_active=True,
            slug__in=[room["category"] for room in story.ROOMS if "category" in room],
        ).values_list("slug", flat=True)
    )
    posts = set(
        list_posts()
        .filter(slug__in=[room["post"] for room in story.ROOMS if "post" in room])
        .values_list("slug", flat=True)
    )
    entrance, *rooms = (
        _hang(hall=hall, pieces=pieces, categories=categories, posts=posts)
        for hall in halls
    )
    context = {
        "entrance": entrance,
        "rooms": rooms,
        "exit": story.EXIT,
        "markers": [entrance, *rooms, story.EXIT],
    }
    return render(request, "shop/pages/our_story.html", context)


def _hang(
    *,
    hall: dict[str, Any],
    pieces: dict[str, Product],
    categories: set[str],
    posts: set[str],
) -> dict[str, Any]:
    """Return hall with the pieces behind its labels and only the links that open."""
    return {
        **hall,
        "exhibits": [
            {**exhibit, "piece": pieces[exhibit["slug"]]}
            for exhibit in hall.get("exhibits", [])
            if exhibit["slug"] in pieces
        ],
        "also": [pieces[slug] for slug in hall.get("also", []) if slug in pieces],
        "category": hall.get("category") if hall.get("category") in categories else "",
        "post": hall.get("post") if hall.get("post") in posts else "",
    }


def robots(request: HttpRequest) -> HttpResponse:
    """Render robots.txt."""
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
    """Render the contact page, or email the posted message to the store's inbox.

    ?subject= preselects the subject. A sent message also notifies Discord, by subject
    and order number only. htmx receives the "form" fragment.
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
