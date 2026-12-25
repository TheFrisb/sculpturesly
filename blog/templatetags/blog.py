from datetime import datetime

from django import template
from django.utils.html import format_html
from django.utils.safestring import SafeString

from blog import ledges
from blog.credits import Credit, draw_credit
from content.days import get_today, read_clock
from content.models import PieceCutout, PostPhoto
from content.prose import to_html
from content.selectors import SMALL_CUTOUT, read_ai_mark
from discovery.selectors import Photo

register = template.Library()


@register.filter
def prose(text: str) -> SafeString:
    """Render the introduction of a topic with its links."""
    return to_html(text)


@register.filter
def day(moment: datetime) -> SafeString:
    """Return the day of a story as a time element, such as 8 February.

    The year follows once that year is over.
    """
    local = read_clock(moment=moment)
    words = f"{local.day} {local:%B}"
    if local.year != get_today().year:
        words = f"{words} {local.year}"
    return _time(local, words)


@register.filter
def full_day(moment: datetime) -> SafeString:
    """Return a day with its year as a time element, such as 8 February 2027."""
    local = read_clock(moment=moment)
    return _time(local, f"{local.day} {local:%B %Y}")


@register.filter
def standing(cutout: PieceCutout | None, photo: Photo | None = None) -> str:
    """Return the shape and the outline of a cut-out as custom properties.

    Args:
        photo: What stands there while there is no cut-out. Its shape counts then.
    """
    aspect = ledges.get_cutout_aspect(cutout=cutout, photo=photo)
    return ledges.write_style(cutout=cutout, a=aspect)


@register.filter
def shown_width(cutout: PieceCutout | None) -> str:
    """Return how wide a cut-out is shown on a ledge, as an img says it in sizes."""
    return ledges.write_sizes(aspect=ledges.get_cutout_aspect(cutout=cutout))


@register.filter
def srcset(cutout: PieceCutout) -> str:
    """Return the two files of a cut-out with their widths."""
    longest = max(cutout.width, cutout.height, 1)
    small = round(cutout.width * min(1, SMALL_CUTOUT / longest))
    if small == cutout.width:
        return f"{cutout.image.url} {cutout.width}w"
    return f"{cutout.small.url} {small}w, {cutout.image.url} {cutout.width}w"


@register.filter
def shape(photo: PostPhoto) -> str:
    """Return the width of a photo divided by its height, such as 0.75."""
    return f"{photo.width / photo.height:g}" if photo.height else "1"


@register.filter
def credit_line(credit: Credit) -> SafeString:
    """Return a credit as one line with its links."""
    return draw_credit(credit=credit)


@register.filter
def mark(photo: PostPhoto) -> str:
    """Return the label on a photo that was made with AI, or an empty text."""
    return read_ai_mark(photo=photo)


def _time(local: datetime, words: str) -> SafeString:
    return format_html('<time datetime="{}">{}</time>', local.date(), words)
