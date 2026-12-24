from collections.abc import Sequence

from django import template

from catalog.models import Category, Collection, Product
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
from common.money import format_money
from common.templatetags.formats import money, name_list, without_article
from content.prose import accent
from discovery.selectors import get_page_url
from shipping.selectors import DeliveryEstimate
from shop.markup import category_crumbs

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
def arrival(estimate: DeliveryEstimate) -> str:
    """Format a delivery's arrival dates, as "18–24 Dec" or "29 Dec – 4 Jan"."""
    earliest, latest = estimate.earliest, estimate.latest
    if earliest == latest:
        return f"{latest.day} {latest:%b}"
    if (earliest.year, earliest.month) == (latest.year, latest.month):
        return f"{earliest.day}–{latest.day} {latest:%b}"
    return f"{earliest.day} {earliest:%b} – {latest.day} {latest:%b}"
