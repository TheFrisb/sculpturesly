"""Draws the text of a story, which is stored as parts and not as HTML."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import SafeString, mark_safe

from blog.credits import Credit, read_credit
from content.documents import (
    PAGE_KINDS,
    Node,
    get_anchors,
    get_attr,
    get_attrs,
    get_mentions,
    get_words,
)
from content.models import PostPhoto
from content.selectors import list_cutouts
from discovery.selectors import (
    PieceState,
    StoryParts,
    get_piece_row,
    get_story_parts,
)

CONTENTS_FROM = 5
SMALL_PHOTO = 640
TEXT_WIDTH = 880
BESIDE_WIDTH = 340
IN_ROW = 3


@dataclass(slots=True)
class Drawing:
    """What a text names, loaded, and what of it stands on the page already.

    shown holds the ids of the pieces that a row by a rule leaves out, and named those
    that stand above the text with their name, which no picture repeats.
    """

    parts: StoryParts
    anchors: list[str]
    named: frozenset[int] = frozenset()
    shown: set[int] = field(default_factory=set)
    is_preview: bool = False
    has_pictures: bool = False


@dataclass(frozen=True, slots=True)
class Text:
    """The drawn text of a story and its headings, each with the id it has there.

    contents is empty for a text with fewer than CONTENTS_FROM sections. has_pieces and
    has_pictures say whether it shows a piece that is for sale and a picture that opens
    in full.
    """

    html: SafeString
    contents: list[tuple[str, str]]
    has_pieces: bool
    has_pictures: bool


def draw_text(
    *, document: Node, shown: Iterable[int] = (), is_preview: bool = False
) -> Text:
    """Draw the text of a story as HTML.

    A link to something that readers cannot open becomes plain words. A picture whose
    photo is gone and a row without a piece in stock are left out.

    Args:
        shown: Ids of the pieces that the page shows above the text.
        is_preview: Also show the places that the writer has not settled.
    """
    drawing = Drawing(
        parts=get_story_parts(mentions=get_mentions(document=document)),
        anchors=get_anchors(document=document),
        named=frozenset(shown),
        shown=set(shown),
        is_preview=is_preview,
    )
    contents = []
    drawn = []
    anchors = iter(drawing.anchors)
    for node in document["content"]:
        if node["type"] == "heading":
            anchor = next(anchors)
            if get_attr(node, "level") == 2:
                contents.append((anchor, get_words(node)))
            drawn.append(_heading(node, anchor, drawing))
        else:
            drawn.append(BLOCKS[node["type"]](node, drawing))
    return Text(
        html=mark_safe("\n".join(part for part in drawn if part)),
        contents=contents if len(contents) >= CONTENTS_FROM else [],
        has_pieces=drawing.shown > drawing.named,
        has_pictures=drawing.has_pictures,
    )


def _heading(node: Node, anchor: str, drawing: Drawing) -> SafeString:
    return format_html(
        '<h{0} id="{1}">{2}</h{0}>',
        get_attr(node, "level"),
        anchor,
        _words(node, drawing),
    )


def _paragraph(node: Node, drawing: Drawing) -> str:
    words = _words(node, drawing)
    return format_html("<p>{}</p>", words) if words.strip() else ""


def _small_print(node: Node, drawing: Drawing) -> str:
    words = _words(node, drawing)
    return format_html('<p class="j-small">{}</p>', words) if words.strip() else ""


def _list(node: Node, drawing: Drawing) -> SafeString:
    tag = "ol" if node["type"] == "orderedList" else "ul"
    items = [
        format_html(
            "<li>{}{}</li>",
            _words(item["content"][0], drawing),
            mark_safe("".join(_list(part, drawing) for part in item["content"][1:])),
        )
        for item in node["content"]
    ]
    return format_html("<{0}>{1}</{0}>", tag, mark_safe("".join(items)))


def _comparison(node: Node, drawing: Drawing) -> SafeString:
    rows = [
        [
            {
                "is_heading": cell["type"] == "tableHeader",
                "lines": [_words(line, drawing) for line in cell["content"]],
            }
            for cell in row["content"]
        ]
        for row in node["content"][0]["content"]
    ]
    has_head = all(cell["is_heading"] for cell in rows[0])
    return render_to_string(
        "blog/blocks/comparison.html",
        {
            "caption": get_attr(node, "caption"),
            "head": rows[0] if has_head else [],
            "rows": rows[1:] if has_head else rows,
        },
    )


def _pictures(node: Node, drawing: Drawing) -> str:
    pictures: list[dict[str, Any]] = []
    named = set(drawing.named)
    for part in node["content"]:
        photo = drawing.parts.photos.get(get_attr(part, "photo"))
        if photo is None:
            continue
        title, line = part["content"]
        credit = read_credit(photo=photo)
        if photo.origin == PostPhoto.Origin.SUPPLIER and photo.product_id in named:
            credit = Credit()
        named.add(photo.product_id or 0)
        pictures.append(
            {
                "photo": photo,
                "alt": get_attr(part, "alt"),
                "title": _words(title, drawing),
                "line": _words(line, drawing),
                "credit": credit,
                "credit_words": str(credit),
                "is_piece": is_on_tint(photo=photo),
            }
        )
    if not pictures:
        return ""
    drawing.has_pictures = True
    is_beside = get_attr(node, "layout") == "beside" or (
        len(pictures) == 1 and pictures[0]["photo"].width < SMALL_PHOTO
    )
    in_row = 1 if is_beside else split_pictures(count=len(pictures))
    rows = [pictures[at : at + in_row] for at in range(0, len(pictures), in_row)]
    for row in rows:
        _set_sizes(row, BESIDE_WIDTH if is_beside else TEXT_WIDTH)
    return render_to_string(
        "blog/blocks/pictures.html",
        {"rows": rows, "layout": "beside" if is_beside else "wide"},
    )


def split_pictures(*, count: int) -> int:
    """Return how many of count pictures stand beside each other on a wide screen."""
    return 2 if count == 4 else min(IN_ROW, count)


def _set_sizes(row: list[dict[str, Any]], width: int) -> None:
    """Say how wide each picture of a row is shown, when all are equally high."""
    whole = sum(picture["photo"].width / picture["photo"].height for picture in row)
    for picture in row:
        share = picture["photo"].width / picture["photo"].height / whole
        picture["sizes"] = f"(min-width: 43.75rem) {width * share:.0f}px, 100vw"


def _piece_row(node: Node, drawing: Drawing) -> str:
    row = get_piece_row(attrs=get_attrs(node), parts=drawing.parts, shown=drawing.shown)
    if not row.pieces:
        return ""
    ids = [piece.product.pk for piece in row.pieces]
    drawing.shown.update(ids)
    count = len(ids)
    cutouts = list_cutouts(product_ids=ids)
    is_picked = bool(get_attr(node, "ids"))
    source = f"From {row.page.name}" if row.page and not is_picked else ""
    return render_to_string(
        "blog/blocks/piece_row.html",
        {
            "heading": get_attr(node, "heading") or source,
            "line": get_attr(node, "line"),
            "row": row,
            "in_row": 3 if count in {3, 5, 6} else min(4, count),
            "pieces": [
                {"piece": piece, "cutout": cutouts.get(piece.product.pk)}
                for piece in row.pieces
            ],
        },
    )


def _gap(node: Node, drawing: Drawing) -> str:
    if not drawing.is_preview:
        return ""
    return format_html('<p class="j-gap">{}</p>', get_attr(node, "text"))


BLOCKS: dict[str, Callable[[Node, Drawing], str]] = {
    "paragraph": _paragraph,
    "smallPrint": _small_print,
    "bulletList": _list,
    "orderedList": _list,
    "comparison": _comparison,
    "pictures": _pictures,
    "pieceRow": _piece_row,
    "gap": _gap,
}


def is_on_tint(*, photo: PostPhoto) -> bool:
    """Return whether a photo stands on the light colour of its topic.

    That is the supplier's photo of a piece on white, whose ground takes the colour.
    """
    return photo.origin == PostPhoto.Origin.SUPPLIER and photo.is_on_white


def _words(node: Node, drawing: Drawing) -> SafeString:
    """Draw the words of a line, those with the same link as one link."""
    drawn = []
    for link, parts in groupby(node.get("content", []), key=_get_link):
        words = "".join(_mark(part) for part in parts)
        drawn.append(_link(link, words, drawing) if link else words)
    return mark_safe("".join(drawn))


def _get_link(node: Node) -> Node | None:
    marks = node.get("marks", [])
    return next((mark for mark in marks if mark["type"] == "link"), None)


def _mark(node: Node) -> str:
    words = escape(node["text"])
    names = {mark["type"] for mark in node.get("marks", [])}
    if "italic" in names:
        words = f"<em>{words}</em>"
    return f"<strong>{words}</strong>" if "bold" in names else words


def _link(link: Node, words: str, drawing: Drawing) -> str:
    kind, pk = get_attr(link, "kind"), get_attr(link, "id")
    address, target = _read_target(kind, pk, get_attr(link, "address"), drawing)
    if not address:
        return words
    follow = format_html(' data-story-link="{}"', target) if target else ""
    return f'<a href="{escape(address)}"{follow}>{words}</a>'


def _read_target(kind: str, pk: Any, address: str, drawing: Drawing) -> tuple[str, str]:
    """Return the address of a link, and what kind of page in the shop it opens."""
    if kind == "address":
        return address, ""
    if kind in PAGE_KINDS:
        page = drawing.parts.pages.get((kind, pk))
        return (page.url, kind) if page else ("", "")
    if kind == "piece":
        piece = drawing.parts.pieces.get(pk)
        if piece is None or piece.state == PieceState.GONE:
            return "", ""
        return reverse("shop:product", args=[piece.product.slug]), "piece"
    post = drawing.parts.stories.get(pk)
    return (reverse("blog:post", args=[post.slug]), "") if post else ("", "")
