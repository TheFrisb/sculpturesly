import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from django import template
from django.conf import settings
from django.templatetags.static import static
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

register = template.Library()

SPRITE = "common/icons.svg"
SPRITE_PATH = Path(__file__).resolve().parent.parent / "static" / SPRITE


@lru_cache(maxsize=1)
def _symbol_ids(modified_at: float) -> frozenset[str]:
    """Return the symbol ids in the sprite, re-read when modified_at changes."""
    return frozenset(re.findall(r'<symbol[^>]*\bid="([^"]+)"', SPRITE_PATH.read_text()))


@register.simple_tag
def icon(name: str, **attrs: Any) -> SafeString:
    """Render an svg element that shows the sprite symbol called name.

    Use as {% icon "cart" class="size-5" %} after {% load icons %}; symbols live in
    common/static/common/icons.svg.

    Args:
        name: The id of a symbol in the sprite.
        **attrs: HTML attributes for the svg element; underscores become dashes,
            class defaults to size-6, and the icon is aria-hidden unless aria_label
            is given.

    Returns:
        The svg markup, with every attribute value escaped.

    Raises:
        TemplateSyntaxError: With DEBUG on, when name is not a symbol in the sprite.
    """
    if settings.DEBUG and name not in _symbol_ids(SPRITE_PATH.stat().st_mtime):
        raise template.TemplateSyntaxError(f"Icon {name!r} is not defined in {SPRITE}")

    attrs.setdefault("class", "size-6")
    if "aria_label" in attrs:
        attrs.setdefault("role", "img")
    else:
        attrs.setdefault("aria_hidden", "true")

    return format_html(
        '<svg {}><use href="{}#{}"></use></svg>',
        format_html_join(
            " ",
            '{}="{}"',
            ((key.replace("_", "-"), value) for key, value in attrs.items()),
        ),
        static(SPRITE),
        name,
    )
