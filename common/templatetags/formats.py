from collections.abc import Iterable
from decimal import Decimal

from django import template
from django.utils.text import capfirst, get_text_list

from common.money import format_money
from common.seo import SITE_NAME

register = template.Library()

SEARCH_TITLE_LENGTH = 60


@register.filter
def money(amount: Decimal | None) -> str:
    """Format amount as 1,234.50 followed by the store currency, empty for None."""
    if amount is None:
        return ""
    return format_money(amount)


@register.filter
def without_article(name: str) -> str:
    """Drop a leading "A " or "An " from name and capitalise what is left."""
    for article in ("a ", "an "):
        if name.lower().startswith(article):
            name = name[len(article) :]
            break
    return capfirst(name)


@register.filter
def name_list(names: Iterable[str]) -> str:
    """Join product names without their articles, such as "Heron, Owl and Fox"."""
    return get_text_list([without_article(name) for name in names], "and")


@register.filter
def page_title(title: str) -> str:
    """Add the shop's name to a page's title, unless a search result would cut it."""
    named = f"{title} · {SITE_NAME}"
    return named if len(named) <= SEARCH_TITLE_LENGTH else title
