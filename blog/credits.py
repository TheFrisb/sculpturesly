from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString

from catalog.models import Product
from catalog.templatetags.pieces import names, size
from common.seo import SITE_NAME
from content.models import PostPhoto
from content.selectors import read_ai_mark

OPEN_LICENCES = "https://creativecommons.org/licenses/"
ONLY_THE_PIECE = "The piece is a real photo, the room is not."


class PartKind(StrEnum):
    """What the words of a credit name, when they are more than words between names."""

    WORDS = "words"
    WORK = "work"
    PIECE = "piece"
    KEEPER = "keeper"
    LICENCE = "licence"


@dataclass(frozen=True, slots=True)
class Part:
    """Some words of a credit, which link to address unless it is empty."""

    words: str
    kind: PartKind = PartKind.WORDS
    address: str = ""


@dataclass(frozen=True, slots=True)
class Credit:
    """What stands under a picture about where it comes from, as parts of a line.

    mark is the label on a picture that was made with AI, or empty.
    """

    parts: Sequence[Part] = ()
    mark: str = ""

    def __str__(self) -> str:
        return "".join(part.words for part in self.parts)


def read_credit(*, photo: PostPhoto) -> Credit:
    """Return the credit of a photo, made from what is known of it.

    Args:
        photo: Its product is best a row of discovery.selectors.get_story_photos, which
            knows its material and its size.
    """
    mark = read_ai_mark(photo=photo)
    match photo.origin:
        case PostPhoto.Origin.OWN:
            return Credit([Part(f"Photo: {SITE_NAME}.")])
        case PostPhoto.Origin.SUPPLIER:
            return Credit(_name_piece(photo.product))
        case PostPhoto.Origin.SCENE:
            piece = _name_piece(photo.product)
            real = Part(f" {ONLY_THE_PIECE}" if piece else ONLY_THE_PIECE)
            return Credit([*piece, real], mark=mark)
        case PostPhoto.Origin.MUSEUM:
            is_open = photo.licence.startswith("by")
            return Credit(_name_licensed(photo) if is_open else _name_free(photo))
    return Credit(mark=mark)


def draw_credit(*, credit: Credit) -> SafeString:
    """Return a credit as HTML, with its links and without a space between its parts."""
    return format_html_join("", "{}", ((_draw_part(part),) for part in credit.parts))


def describe_piece(*, product: Product) -> str:
    """Return the material and size of a piece as part of a sentence: bronze, 75 cm."""
    material = names(getattr(product, "materials", []))
    size_text = size(product) if hasattr(product, "size_mm") else ""
    parts = [f"{material[:1].lower()}{material[1:]}", size_text]
    return ", ".join(part for part in parts if part)


def _draw_part(part: Part) -> str:
    words = part.words
    if part.kind == PartKind.WORK:
        words = format_html("<cite>{}</cite>", words)
    if not part.address:
        return words
    if part.kind == PartKind.PIECE:
        link = '<a href="{}" data-story-link="piece">{}</a>'
    elif part.kind == PartKind.LICENCE:
        link = '<a href="{}" rel="license">{}</a>'
    else:
        link = '<a href="{}">{}</a>'
    return format_html(link, part.address, words)


def _name_licensed(photo: PostPhoto) -> list[Part]:
    """Name a picture under an open licence, which asks for its photographer."""
    name, _, version = photo.licence.rpartition("-")
    source = photo.address
    parts = []
    if photo.title:
        parts = [Part(photo.title, PartKind.WORK, source), Part(". ")]
        source = ""
    if photo.maker:
        parts.append(Part(f"Photo: {photo.maker}, "))
    licence = f"{OPEN_LICENCES}{name}/{version}/"
    parts.append(Part(photo.get_licence_display(), PartKind.LICENCE, licence))
    if photo.holder:
        parts += [Part(", via "), Part(photo.holder, PartKind.KEEPER, source)]
    return [*parts, _end(photo)]


def _name_free(photo: PostPhoto) -> list[Part]:
    """Name a picture without rights: who made it, what it is and who keeps it."""
    source = photo.address
    made = []
    if photo.maker:
        made.append(Part(photo.maker))
    if photo.title:
        made.append(Part(photo.title, PartKind.WORK, source))
        source = ""
    if photo.year:
        made.append(Part(photo.year))
    parts = [piece for part in made for piece in (Part(", "), part)][1:]
    if photo.holder:
        parts += [Part(". ")] if parts else []
        parts.append(Part(photo.holder, PartKind.KEEPER, source))
    return [*parts, _end(photo)] if parts else []


def _end(photo: PostPhoto) -> Part:
    return Part(". Cropped." if photo.is_changed else ".")


def _name_piece(product: Product | None) -> list[Part]:
    """Name a piece; its name links to its page while it is for sale."""
    if product is None:
        return []
    facts = describe_piece(product=product)
    is_listed = hasattr(product, "size_mm")
    page = reverse("shop:product", args=[product.slug]) if is_listed else ""
    return [
        Part(product.name, PartKind.PIECE, page),
        Part(f", {facts}." if facts else "."),
    ]
