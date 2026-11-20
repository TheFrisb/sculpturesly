import re

from django import template
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from content.prose import to_html, to_plain
from content.selectors import MARK_END, MARK_START

register = template.Library()
STARRED = re.compile(r"\*(.+?)\*")


@register.filter
def prose(text: str) -> SafeString:
    """Render a section's text as paragraphs, lists, bold, italic and links."""
    return to_html(text)


@register.filter
def plain(text: str) -> str:
    """Drop the editor's marks from text, such as the asterisks of a title."""
    return to_plain(text)


@register.filter
def marked(text: str) -> SafeString:
    """Escape a search_posts headline, mark its matches and accent its starred words."""
    html = escape(text).replace(MARK_START, "<mark>").replace(MARK_END, "</mark>")
    return mark_safe(STARRED.sub(r"<em>\1</em>", html))


@register.filter
def has_match(text: str) -> bool:
    """Tell whether a search_posts headline holds a match."""
    return MARK_START in text
