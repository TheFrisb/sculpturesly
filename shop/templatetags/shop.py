import re
from collections.abc import Sequence, Sized
from datetime import date
from decimal import Decimal

from django import template
from django.conf import settings
from django.contrib.humanize.templatetags.humanize import apnumber
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import SafeString, mark_safe

from catalog.models import Category, Collection, CollectionGroup, ProductImage
from catalog.templatetags.pieces import (
    centimetres,
    compared,
    exact_centimetres,
    kilograms,
    longest_first,
    names,
    price,
    size_letters,
    sizes,
    specs,
    variant_specs,
)
from common.money import quantize
from common.templatetags.formats import money, name_list, without_article
from content.prose import accent
from discovery.selectors import get_page_url
from quotes.selectors import CartOffer
from shipping.selectors import DeliveryEstimate, ParcelUse
from shop.cart_layout import CartLayout, RemovedLine, get_cart_layout
from shop.markup import category_crumbs
from shop.scale import Stance, get_stance

LAST_PART = re.compile(r"(?<=[&,] )[^&,]+$")
TEXT_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
STRONG = re.compile(r"\*\*(.+?)\*\*")
MEASURE = re.compile(r"(\d) (kg|cm)\b")
HYPHENATED = re.compile(r"\w+(?:-\w+)+")

register = template.Library()
for shared in (
    money,
    without_article,
    name_list,
    centimetres,
    compared,
    kilograms,
    specs,
    variant_specs,
    exact_centimetres,
    sizes,
    longest_first,
    size_letters,
    names,
    price,
    accent,
):
    register.filter(shared)


@register.filter
def page_url(page: Category | Collection) -> str:
    """Return the address of a page of pieces."""
    return get_page_url(page=page)


@register.filter
def headline(page: Category | Collection | CollectionGroup) -> SafeString:
    """Return the headline of a page: its own, or its name with an accent.

    Of a name in parts, such as "Mirrors & wall decor", the last one has the accent.
    """
    if page.heading:
        return accent(page.heading)
    start = match.start() if (match := LAST_PART.search(page.name)) else 0
    return accent(f"{page.name[:start]}*{page.name[start:]}.*")


@register.filter
def unbroken(name: str) -> SafeString:
    """Escape a name and keep its hyphenated words on one line."""
    return mark_safe(
        HYPHENATED.sub(r'<span class="whitespace-nowrap">\g<0></span>', escape(name))
    )


@register.filter
def half(items: Sized) -> int:
    """Return how many rows items take in two columns."""
    return -(-len(items) // 2)


@register.filter
def crumbs(path: Sequence[Category]) -> list[tuple[str, str]]:
    """Return the name and the address of each category, for the breadcrumb."""
    return category_crumbs(path=path)


@register.filter
def amount(value: Decimal) -> str:
    """Format a sum without its currency, where the total below names it."""
    return f"{quantize(value):,}"


@register.simple_tag
def cart_layout(offer: CartOffer, removed: RemovedLine | None = None) -> CartLayout:
    """Arrange the pieces of a cart for its drawer and its page."""
    return get_cart_layout(offer=offer, removed=removed or None)


@register.filter
def stance(image: ProductImage | None) -> Stance | None:
    """Return how to lay a cut-out photo; None for a photo with a background."""
    if not image or image.is_styled:
        return None
    return get_stance(image=image)


@register.filter
def parcel_note(parcels: ParcelUse | None) -> str:
    """Say in one sentence what the parcels of a delivery mean for its price."""
    if parcels is None:
        return ""
    if parcels.count > 1:
        return _several_parcels(parcels)
    if parcels.spare_pieces:
        kilograms = _whole_kilograms(parcels.spare_grams)
        if parcels.spare_pieces == 1:
            return f"One more, up to {kilograms} kg, travels for this price."
        count = _in_words(parcels.spare_pieces).capitalize()
        return f"{count} more, up to {kilograms} kg in all, travel for this price."
    if parcels.next_price:
        return (
            f"One more starts a second parcel, from {amount(parcels.next_price)} extra."
        )
    return ""


@register.filter
def arrival(estimate: DeliveryEstimate, month: str = "%b") -> str:
    """Format a delivery's arrival dates, as "18–24 Dec" or "29 Dec – 4 Jan".

    Args:
        month: Format of the month; "%B" writes it out.
    """
    earliest, latest = estimate.earliest, estimate.latest
    if earliest == latest:
        return f"{latest.day} {latest:{month}}"
    if (earliest.year, earliest.month) == (latest.year, latest.month):
        return f"{earliest.day}–{latest.day} {latest:{month}}"
    return f"{earliest.day} {earliest:{month}} – {latest.day} {latest:{month}}"


@register.simple_tag
def day_span(first: date, last: date) -> SafeString:
    """Write out one day or a range, as "4 January" or "29 December to 4 January".

    Each day is a time element that carries its full date.
    """
    ends = _day(last, f"{last.day}\N{NO-BREAK SPACE}{last:%B}")
    if first == last:
        return ends
    words = f"{first.day}\N{NO-BREAK SPACE}{first:%B}"
    if (first.year, first.month) == (last.year, last.month):
        words = str(first.day)
    return format_html("{} to {}", _day(first, words), ends)


def _day(day: date, words: str) -> SafeString:
    """Return the words for a day as a time element."""
    return format_html('<time datetime="{}">{}</time>', day.isoformat(), words)


@register.filter
def short_amount(value: Decimal) -> str:
    """Format a sum without its currency, and without the cents of a whole one."""
    return f"{quantize(value):,}".removesuffix(".00")


@register.filter
def help_text(text: str) -> SafeString:
    """Turn the marks in a text of the help pages into HTML.

    [words](target) is a link, where target is a web address or a route name with
    perhaps a #section, **words** are bold, and {mail} is the shop's email address, or
    a link to the contact page while CONTACT_EMAIL is empty.
    """
    address = settings.CONTACT_EMAIL
    mail = f"[{address}](mailto:{address})" if address else "[us](shop:contact)"
    marked = escape(text.replace("{mail}", mail))
    linked = TEXT_LINK.sub(_help_link, marked)
    return mark_safe(MEASURE.sub(r"\1&nbsp;\2", STRONG.sub(r"<b>\1</b>", linked)))


def _help_link(match: re.Match[str]) -> str:
    """Return the link for a [words](target) in a text of the help pages."""
    words, target = match.groups()
    if target.startswith("https:"):
        outside = 'target="_blank" rel="noopener"'
        return f'<a class="link" href="{target}" {outside}>{words}</a>'
    if not target.startswith("mailto:"):
        route, mark, section = target.partition("#")
        target = f"{reverse(route)}{mark}{section}"
    return f'<a class="link wrap-anywhere" href="{target}">{words}</a>'


def _several_parcels(parcels: ParcelUse) -> str:
    """Word a delivery of two parcels or more."""
    count = _in_words(parcels.count)
    if parcels.is_full:
        return f"{count.capitalize()} full parcels, the most one online order holds."
    if parcels.price_each is None:
        return f"Travels in {count} parcels."
    each = amount(parcels.price_each)
    if parcels.count == 2:
        return f"Includes {each} for a second parcel."
    return f"Travels in {count} parcels, {each} each."


def _in_words(count: int) -> str:
    """Spell a number up to nine, and write a higher one in figures."""
    return str(apnumber(count))


def _whole_kilograms(grams: int) -> int:
    """Return grams as kilograms, rounded down so that it is never too much."""
    return grams // 1000
