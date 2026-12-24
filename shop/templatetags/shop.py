from collections.abc import Sequence
from decimal import Decimal

from django import template
from django.contrib.humanize.templatetags.humanize import apnumber

from catalog.models import Category, Collection, Product, ProductImage
from catalog.templatetags.pieces import (
    centimetres,
    compared,
    exact_centimetres,
    kilograms,
    longest_first,
    names,
    size_letters,
    sizes,
    specs,
    variant_specs,
)
from common.money import format_money, quantize
from common.templatetags.formats import money, name_list, without_article
from content.prose import accent
from discovery.selectors import get_page_url
from quotes.selectors import CartOffer
from shipping.selectors import DeliveryEstimate, ParcelUse
from shop.cart_layout import CartLayout, RemovedLine, get_cart_layout
from shop.markup import category_crumbs
from shop.scale import Stance, get_stance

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
    accent,
):
    register.filter(shared)


@register.filter
def page_url(page: Category | Collection) -> str:
    """Return the address of a page of pieces."""
    return get_page_url(page=page)


@register.filter
def crumbs(path: Sequence[Category]) -> list[tuple[str, str]]:
    """Return the name and the address of each category, for the breadcrumb."""
    return category_crumbs(path=path)


@register.filter
def price(product: Product) -> str:
    """Format a list_products row's price; "From 120.00 EUR" when variants differ."""
    lowest = getattr(product, "min_price", None)
    if lowest is None:
        return ""
    highest = getattr(product, "max_price", None)
    amount = format_money(lowest)
    return f"From {amount}" if highest not in (None, lowest) else amount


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
