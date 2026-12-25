from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from catalog.models import Category, Collection, Product, ProductVariant
from catalog.selectors import list_products, prefetch_materials
from common.htmx import render_page
from common.requests import read_id
from common.turnstile import human_required
from content.services import report_mistake
from discovery.selectors import get_page_url
from mailer.services import send_email
from notifications.services import notify_contact_message
from shop.copy import story
from shop.forms import CONTACT_SUBJECTS, CONTACT_TOPICS, STORY_TOPIC, ContactForm
from shop.journal import get_asked_story, get_named_story
from suppliers.selectors import annotate_sold_out

PHOTO_REQUEST = (
    "Could you send me more photos of this piece? I would like to see the back and "
    "the base."
)


def our_story(request: HttpRequest) -> HttpResponse:
    """Render the Our story page: the shop as a museum of five rooms.

    Each label on a wall is a listed piece, sold out or not. A piece that is
    unpublished, adult or gone loses its label, and a room loses its link to a
    category that is inactive, or to a collection or a Journal story that is not
    published.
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
    urls = _get_page_urls()
    entrance, *rooms = (_hang(hall=hall, pieces=pieces, urls=urls) for hall in halls)
    context = {
        "entrance": entrance,
        "rooms": rooms,
        "exit": story.EXIT,
        "markers": [entrance, *rooms, story.EXIT],
    }
    return render(request, "shop/pages/our_story.html", context)


def _get_page_urls() -> dict[tuple[str, str], str]:
    """Return the addresses of the pages that the rooms lead to, by kind and slug."""
    shown = {
        "category": Category.objects.filter(is_active=True),
        "collection": Collection.objects.filter(is_published=True).select_related(
            "opens_category", "opens_collection"
        ),
    }
    return {
        (kind, page.slug): get_page_url(page=page)
        for kind, pages in shown.items()
        for page in pages.filter(
            slug__in=[room[kind] for room in story.ROOMS if kind in room]
        )
    }


def _hang(
    *,
    hall: dict[str, Any],
    pieces: dict[str, Product],
    urls: dict[tuple[str, str], str],
) -> dict[str, Any]:
    """Return hall with the pieces behind its labels and only the links that open."""
    kind = "category" if "category" in hall else "collection"
    return {
        **hall,
        "exhibits": [
            {**exhibit, "piece": pieces[exhibit["slug"]]}
            for exhibit in hall.get("exhibits", [])
            if exhibit["slug"] in pieces
        ],
        "also": [pieces[slug] for slug in hall.get("also", []) if slug in pieces],
        "url": urls.get((kind, hall.get(kind, "")), ""),
        "post": get_named_story(slug=hall["post"]) if "post" in hall else None,
    }


def robots(request: HttpRequest) -> HttpResponse:
    """Render robots.txt."""
    return render(request, "shop/robots.txt", content_type="text/plain")


def llms(request: HttpRequest) -> HttpResponse:
    """Render llms.txt, a plain-text guide to the shop for language models."""
    return render(
        request,
        "shop/llms.txt",
        {"currency": settings.STORE_CURRENCY},
        content_type="text/plain; charset=utf-8",
    )


@require_http_methods(["GET", "POST"])
@human_required
def contact(request: HttpRequest) -> HttpResponse:
    """Render the contact page, or email the posted message to the store's inbox.

    ?subject= preselects the topic, and ?piece= names the variant the question is
    about, which the page shows and the email carries, and so does ?story= for a public
    story. ?ask=photos beside a piece starts the message with a request for more photos.
    The email is about the topic's label, or about the subject the customer typed for
    "Something else". A sent message also notifies Discord, by the topic's label, the
    piece and the order number only, and the analytics event carries the topic's key;
    neither gets the typed subject. One about a story also asks for a look at it in the
    admin. htmx receives the "form" fragment.
    """
    piece = _asked_piece(pk=read_id(request, "piece"))
    asked_story = get_asked_story(pk=read_id(request, "story"))
    is_sent = False
    subject_key = sender = ""
    if request.method == "POST":
        form = ContactForm(request.POST)
        is_valid = form.is_valid()
        piece = _asked_piece(pk=form.cleaned_data.get("piece"))
        asked_story = get_asked_story(pk=form.cleaned_data.get("story"))
        if is_valid:
            post = asked_story.card.post if asked_story is not None else None
            details = {**form.cleaned_data, "piece": piece, "story": post}
            subject_key = details["subject"]
            sender = details["email"]
            label = dict(CONTACT_SUBJECTS)[subject_key]
            details["subject"] = details.pop("other_subject") or label
            send_email(
                to=settings.STORE_INBOX_EMAIL,
                template="shop/emails/contact_message",
                context=details,
            )
            notify_contact_message(
                subject=label, order_number=details["order_number"], variant=piece
            )
            if subject_key == STORY_TOPIC and post is not None:
                report_mistake(post=post)
            form = ContactForm()
            piece = asked_story = None
            is_sent = True
    else:
        asks_photos = piece is not None and request.GET.get("ask") == "photos"
        form = ContactForm(
            initial={
                "subject": request.GET.get("subject", ""),
                "message": PHOTO_REQUEST if asks_photos else "",
            }
        )
    context = {
        "form": form,
        "topics": CONTACT_TOPICS,
        "piece": piece,
        "story": asked_story,
        "is_sent": is_sent,
    }
    response = render_page(request, "shop/pages/contact.html", context, partial="form")
    if is_sent:
        track(response, Event.CONTACT_MESSAGE_SENT, subject=subject_key)
        track_conversion(request, response, Conversion.CONTACT, email=sender)
    return response


def _asked_piece(*, pk: int | None) -> ProductVariant | None:
    """Return the published variant a question is about; None when there is none."""
    if pk is None:
        return None
    return (
        ProductVariant.objects.filter(pk=pk, product__is_published=True)
        .select_related("product")
        .prefetch_related("product__images", prefetch_materials("product__"))
        .first()
    )
