from typing import Any

from django.conf import settings
from django.db.models import Count, Max, Min
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from catalog.models import Collection, ProductVariant
from catalog.selectors import list_products, prefetch_materials
from common.htmx import render_page
from common.requests import read_id
from common.seo import structured_data, web_page
from common.turnstile import human_required
from content.selectors import get_room_photos, list_posts
from content.services import report_mistake
from discovery.selectors import get_page_url
from mailer.services import send_email
from notifications.services import notify_contact_message
from shipping.selectors import (
    get_delivery_choices,
    list_delivery_destinations,
    read_rate_table,
)
from shop import markup
from shop.copy import story
from shop.copy.help import CONTACT, HELP_PAGES
from shop.delivery_guide import get_rates_sentence
from shop.forms import CONTACT_SUBJECTS, CONTACT_TOPICS, STORY_TOPIC, ContactForm
from shop.journal import get_asked_story
from suppliers.selectors import annotate_sold_out

LISTED_STORIES = 50
PHOTO_REQUEST = (
    "Could you send me more photos of this piece? I would like to see the back and "
    "the base."
)


def our_story(request: HttpRequest) -> HttpResponse:
    """Render the Our story page: who runs the shop and how they choose.

    A pictured piece is linked while it is listed, and its price shows while it can be
    bought. A room shows while its collection is published, and its piece while that can
    be bought.
    """
    skus = [
        story.HERON,
        story.COCKATOOS,
        *(line["sku"] for half in story.INSTEAD for line in half["lines"]),
    ]
    variants = ProductVariant.objects.filter(sku__in=skus)
    pks = dict(variants.values_list("sku", "product_id"))
    listed = annotate_sold_out(products=list_products()).in_bulk(pks.values())
    pieces = {sku: listed[pk] for sku, pk in pks.items() if pk in listed}
    countries = [place.country for place in list_delivery_destinations()]
    store = markup.store(countries=countries) | {
        "founder": [
            {"@type": "Person", "name": name, "jobTitle": "Founder"}
            for name in story.FOUNDERS
        ],
    }
    context = {
        "heron": pieces.get(story.HERON),
        "cockatoos": pieces.get(story.COCKATOOS),
        "founders": story.FOUNDERS,
        "table_alt": story.TABLE_ALT,
        "instead": [
            half
            | {
                "lines": [
                    line | {"piece": pieces.get(line["sku"])} for line in half["lines"]
                ]
            }
            for half in story.INSTEAD
        ],
        "rooms": _list_rooms(),
        "page_description": story.DESCRIPTION,
        "structured_data": structured_data(
            web_page(
                kind="AboutPage",
                name="Our story",
                path=reverse("shop:our-story"),
                description=story.DESCRIPTION,
                mainEntity=store,
            )
        ),
    }
    return render(request, "shop/pages/our_story.html", context)


def _list_rooms() -> list[dict[str, Any]]:
    """Return the photos of the published rooms with the address of each room."""
    photos = get_room_photos()
    pages = Collection.objects.filter(pk__in=photos, is_published=True).select_related(
        "opens_category", "opens_collection"
    )
    rooms = [
        {
            "photo": photos[page.pk].room,
            "piece": photos[page.pk].product,
            "url": get_page_url(page=page),
        }
        for page in pages
    ]
    return sorted(rooms, key=lambda room: room["photo"].sortable_order)


def favicon(request: HttpRequest) -> HttpResponse:
    """Redirect the address browsers ask for by themselves to the icon file."""
    return redirect(static("shop/favicon.ico"))


def webmanifest(request: HttpRequest) -> HttpResponse:
    """Render site.webmanifest, which names the icons for a phone's home screen."""
    return render(
        request, "shop/site.webmanifest", content_type="application/manifest+json"
    )


def robots(request: HttpRequest) -> HttpResponse:
    """Render robots.txt."""
    return render(request, "shop/robots.txt", content_type="text/plain")


def llms(request: HttpRequest) -> HttpResponse:
    """Render llms.txt, a plain-text guide to the shop for language models.

    It names the newest public stories, and leaves the Journal out without any.
    """
    in_stock = annotate_sold_out(products=list_products()).filter(is_sold_out=False)
    rates = read_rate_table()
    context = {
        "currency": settings.STORE_CURRENCY,
        "stock": in_stock.aggregate(
            total=Count("pk", distinct=True),
            lowest=Min("min_price"),
            highest=Max("min_price"),
        ),
        "shop": markup.DESCRIPTION,
        "legal_name": markup.LEGAL_NAME,
        "return_days": markup.RETURN_DAYS,
        "rates_sentence": get_rates_sentence(rates=rates),
        "asked": get_delivery_choices(priced=rates.destinations).asked,
        "posts": list_posts()[:LISTED_STORIES],
    }
    return render(
        request,
        "shop/llms.txt",
        context,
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
    admin. Once a message is sent, the page says where the answer goes in place of the
    form. htmx receives the "form" fragment.
    """
    piece = _asked_piece(pk=read_id(request, "piece"))
    asked_story = get_asked_story(pk=read_id(request, "story"))
    subject_key = sent_to = ""
    if request.method == "POST":
        form = ContactForm(request.POST)
        is_valid = form.is_valid()
        piece = _asked_piece(pk=form.cleaned_data.get("piece"))
        asked_story = get_asked_story(pk=form.cleaned_data.get("story"))
        if is_valid:
            post = asked_story.card.post if asked_story is not None else None
            details = {**form.cleaned_data, "piece": piece, "story": post}
            subject_key = details["subject"]
            sent_to = details["email"]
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
    else:
        asks_photos = piece is not None and request.GET.get("ask") == "photos"
        form = ContactForm(
            initial={
                "subject": request.GET.get("subject", ""),
                "message": PHOTO_REQUEST if asks_photos else "",
            }
        )
    context = {
        **CONTACT,
        "help_pages": HELP_PAGES,
        "form": form,
        "topics": CONTACT_TOPICS,
        "piece": piece,
        "story": asked_story,
        "sent_to": sent_to,
        "structured_data": structured_data(
            web_page(
                kind="ContactPage",
                name=CONTACT["title"],
                path=reverse("shop:contact"),
                description=CONTACT["description"],
                mainEntity=markup.store(
                    countries=[place.country for place in list_delivery_destinations()]
                ),
            )
        ),
    }
    response = render_page(request, "shop/pages/contact.html", context, partial="form")
    if sent_to:
        track(response, Event.CONTACT_MESSAGE_SENT, subject=subject_key)
        track_conversion(request, response, Conversion.CONTACT, email=sent_to)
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
