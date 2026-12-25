"""Turns text with the marks of content.prose into the form of content.documents."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from django.db import models

from catalog.models import Category, Collection, Product
from content.documents import EMPTY_BODY, Node, is_address
from content.models import Post, PostSection
from content.prose import BLOCK_BREAK, ITEM, MARK

LINKED: dict[str, tuple[str, type[models.Model]]] = {
    "product": ("piece", Product),
    "category": ("category", Category),
    "collection": ("collection", Collection),
    "blog": ("story", Post),
}


def to_document(
    *, sections: Iterable[PostSection], photos: Mapping[str, int] | None = None
) -> Node:
    """Return the sections of a story as one text, in the order the page showed them.

    A pull quote becomes a paragraph in italics.

    Args:
        photos: The id of the PostPhoto that holds each section's photo, by the name of
            its file. The photo of a section without one is left out.
    """
    content = []
    for section in sections:
        if section.heading:
            content.append({"type": "heading", "content": _words(section.heading)})
        content += to_blocks(text=section.text)
        if section.quote:
            italic = [{"type": "italic"}]
            content.append(
                {
                    "type": "paragraph",
                    "content": to_inline(text=section.quote, marks=italic),
                }
            )
        photo = (photos or {}).get(section.image.name)
        if photo is not None:
            content.append(
                {
                    "type": "pictures",
                    "attrs": {"layout": str(section.image_layout)},
                    "content": [
                        {
                            "type": "photo",
                            "attrs": {"photo": photo, "alt": section.alt},
                            "content": [
                                {"type": "photoTitle"},
                                {
                                    "type": "photoLine",
                                    "content": to_inline(text=section.caption),
                                },
                            ],
                        }
                    ],
                }
            )
    return {"type": "doc", "content": content} if content else EMPTY_BODY


def to_blocks(*, text: str) -> list[Node]:
    """Return text as paragraphs and lists, with its links, bold and italic."""
    blocks = []
    for block in BLOCK_BREAK.split(text.replace("\r\n", "\n").strip()):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if lines and all(line.startswith(ITEM) for line in lines):
            blocks.append(
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [_paragraph(line.removeprefix(ITEM))],
                        }
                        for line in lines
                    ],
                }
            )
        else:
            blocks += [_paragraph(line) for line in lines]
    return blocks


def to_inline(*, text: str, marks: Iterable[Node] = ()) -> list[Node]:
    """Return one line as words with their marks.

    A link to an address that no link can lead to stays as it was typed.
    """
    nodes: list[Node] = []
    marks = list(marks)
    end = 0
    for match in MARK.finditer(text):
        nodes += _words(text[end : match.start()], marks)
        end = match.end()
        if match["bold"] is not None:
            nodes += to_inline(text=match["bold"], marks=_add(marks, {"type": "bold"}))
        elif match["italic"] is not None:
            nodes += to_inline(
                text=match["italic"], marks=_add(marks, {"type": "italic"})
            )
        elif is_address(value=match["address"]):
            link = {"type": "link", "attrs": to_link(address=match["address"])}
            nodes += to_inline(text=match["label"], marks=_add(marks, link))
        else:
            nodes += _words(match[0], marks)
    return nodes + _words(text[end:], marks)


def to_link(*, address: str) -> dict[str, Any]:
    """Return an address as the values of a link.

    An address of a piece, a page or a story of the shop becomes a link to the thing
    itself, which stays right when its address changes.
    """
    parts = urlsplit(address)
    steps = [step for step in parts.path.split("/") if step]
    if not (parts.netloc or parts.query or parts.fragment) and len(steps) == 2:
        kind, model = LINKED.get(steps[0], ("", None))
        if model is not None:
            pk = (
                model.objects.filter(slug=steps[1]).values_list("pk", flat=True).first()
            )
            if pk is not None:
                return {"kind": kind, "id": pk, "address": ""}
    return {"kind": "address", "id": None, "address": address}


def _paragraph(line: str) -> Node:
    return {"type": "paragraph", "content": to_inline(text=line)}


def _add(marks: list[Node], mark: Node) -> list[Node]:
    return (
        marks if any(row["type"] == mark["type"] for row in marks) else [*marks, mark]
    )


def _words(text: str, marks: Sequence[Node] = ()) -> list[Node]:
    if not text:
        return []
    node: Node = {"type": "text", "text": text}
    return [node | {"marks": list(marks)} if marks else node]
