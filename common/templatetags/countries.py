from django import template

from common.countries import COUNTRIES

register = template.Library()


@register.filter
def country_name(code: str) -> str:
    """Return the English name of a country code, or the code when it is unknown."""
    return COUNTRIES.get(code, code)
