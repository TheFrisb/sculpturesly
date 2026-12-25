from typing import Any

from django.utils.text import slugify

from catalog.models import Product
from content.documents import Node, empty_story
from content.models import PieceCutout, Post, PostPhoto, Topic
from content.services import (
    delete_story,
    publish_story,
    save_draft,
    start_story,
    take_offline,
)


def text(words: str, *marks: Node) -> Node:
    """Return words of a text, with their marks."""
    node: Node = {"type": "text", "text": words}
    return node | {"marks": list(marks)} if marks else node


def link(
    words: str, kind: str = "address", pk: int | None = None, address: str = ""
) -> Node:
    """Return words that link to a piece, a page, a story or an address."""
    mark = {"type": "link", "attrs": {"kind": kind, "id": pk, "address": address}}
    return text(words, mark)


def paragraph(*parts: str | Node) -> Node:
    """Return a paragraph of words, which may carry marks."""
    return {
        "type": "paragraph",
        "content": [text(part) if isinstance(part, str) else part for part in parts],
    }


def heading(words: str, level: int = 2) -> Node:
    """Return a section heading."""
    return {"type": "heading", "attrs": {"level": level}, "content": [text(words)]}


def story_data(title: str, *blocks: Node, **values: Any) -> dict[str, Any]:
    """Return the working copy of a story with an answer and, by default, one line."""
    body = {"type": "doc", "content": list(blocks) or [paragraph("It depends.")]}
    return empty_story(
        title=title, standfirst=f"{title} in one line.", body=body, **values
    )


def make_topic(name: str = "Meaning", **fields: Any) -> Topic:
    """Return the topic of this name, created with fields when it is new."""
    topic, _ = Topic.objects.get_or_create(
        slug=slugify(name), defaults={"name": name, **fields}
    )
    return topic


def make_story(
    title: str, *blocks: Node, topic: Topic | None = None, **values: Any
) -> Post:
    """Create a public story as the writing screen does.

    Args:
        blocks: The parts of its text.
        **values: Fields of its working copy.
    """
    post = start_story()
    data = story_data(title, *blocks, topic=(topic or make_topic()).pk, **values)
    save_draft(post=post, data=data, version=0, window="test")
    return publish_story(post=post, version=1)


def put_offline(post: Post, **options: Any) -> Post:
    """Take a story offline, asked from a window that shows its newest text."""
    return take_offline(post=post, version=_read_version(post), **options)


def put_away(post: Post) -> Post:
    """Delete a story, asked from a window that shows its newest text."""
    return delete_story(post=post, version=_read_version(post))


def make_photo(**fields: Any) -> PostPhoto:
    """Create a photo of the shop's own without a file and without writing copies."""
    values: dict[str, Any] = {"image": "photo.jpg", "name": "photo.jpg"}
    values |= {"origin": "own", "width": 1200, "height": 800, "is_ready": True}
    return PostPhoto.objects.bulk_create([PostPhoto(**values | fields)])[0]


def make_cutout(product: Product, **fields: Any) -> PieceCutout:
    """Create the cut-out of a piece without writing its files."""
    values: dict[str, Any] = {"source": "piece.webp", "image": "cut.webp"}
    values |= {"small": "small.webp"}
    values |= {"outline": "outline.webp", "width": 500, "height": 1000}
    return PieceCutout.objects.create(product=product, **{**values, **fields})


def _read_version(post: Post) -> int:
    return Post.objects.values_list("version", flat=True).get(pk=post.pk)
