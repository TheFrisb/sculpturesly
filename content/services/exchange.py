import hashlib
import logging
import uuid
from enum import StrEnum
from typing import Any

from django.core.files.base import ContentFile, File
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models.functions import Upper

from catalog.models import AttributeValue, ProductVariant
from content.documents import PAGE_KINDS, Node, get_attr, walk
from content.draft_file import (
    LARGEST_FILE,
    DraftFile,
    DraftPhoto,
    join_words,
    read_draft_file,
)
from content.exceptions import (
    BrokenStoryError,
    NotAPhotoError,
    PhotoTooSmallError,
    UnreadableDraftError,
    UnreadablePhotoError,
)
from content.models import Post, PostDraft, PostPhoto, Topic
from content.selectors.exchange import read_address, read_photo
from content.selectors.stories import get_moved_topic
from content.services.drafts import save_draft, start_story
from content.services.photos import describe_photo, keep_photo

logger = logging.getLogger(__name__)

MATERIAL = "material"
GAP_LETTERS = 300
GAPS = {
    "piece": ("piece", "The shop has no piece {}."),
    "material": ("piece", "The shop has no material {}."),
    "page": ("page", "The shop has no page {}."),
    "link": ("page", "The shop has no page {}."),
    "topic": ("page", "The shop has no topic {}."),
    "photo": ("picture", "The shop has no photo {}."),
    "details": ("picture", "The shop has other details of the photo {} and kept them."),
}
CREDITS = (
    "origin",
    "product_id",
    "maker",
    "title",
    "year",
    "holder",
    "address",
    "licence",
    "licence_read_on",
    "is_changed",
)
PHOTO_FAULTS = {
    NotAPhotoError.code: "is not a JPEG, PNG, WebP or AVIF picture",
    UnreadablePhotoError.code: "is damaged or far too large",
    PhotoTooSmallError.code: "is too small to show",
}


class Arrival(StrEnum):
    """Where a draft from a file has gone.

    NEW is a story of its own. BESIDE are changes that wait beside the public story of
    the same address. SECOND is a story of its own too, because somebody has already
    worked on a draft of it.
    """

    NEW = "new"
    BESIDE = "beside"
    SECOND = "second"


class _Shop:
    """What the shop has under the names in a file, and what it turns out to lack."""

    def __init__(self, **known: dict[str, Any]) -> None:
        self._known = known
        self._gaps: list[Node] = []

    def find(self, thing: str, name: str) -> Any:
        """Return what a name stands for, or None and leave a gap that says so."""
        found = self._known[thing].get(name)
        if found is None and name:
            self.leave_gap(thing, name)
        return found

    def leave_gap(self, thing: str, name: str) -> None:
        kind, text = GAPS[thing]
        attrs = {"kind": kind, "text": text.format(name)[:GAP_LETTERS]}
        gap = {"type": "gap", "attrs": attrs}
        if gap not in self._gaps:
            self._gaps.append(gap)

    def take_gaps(self) -> list[Node]:
        """Return the gaps that were left since the last call."""
        gaps, self._gaps = self._gaps, []
        return gaps


def bring_in_draft(*, file: File) -> Post:
    """Make a draft from a file that was written elsewhere.

    What the shop does not have leaves a gap where it was asked for, and a link to it
    leaves its words. A file with the address of a public story waits beside that story
    as its changes, unless some wait there already.

    Returns:
        The story, with one attribute more: arrival, the Arrival of this draft.

    Raises:
        UnreadableDraftError: when the file is not a story; nothing is added.
    """
    draft = read_draft_file(content=file.read(LARGEST_FILE + 1))
    stored: list[str] = []
    try:
        with transaction.atomic():
            post, arrival = _place(_settle_story(draft, stored))
    except Exception as error:
        for name in stored:
            default_storage.delete(name)
        if isinstance(error, BrokenStoryError):
            reason = (error.params or {})["reason"]
            raise UnreadableDraftError(reason=reason) from error
        raise
    logger.info("Draft brought in as story %s", post.pk)
    brought: Any = post
    brought.arrival = arrival
    return brought


def _settle_story(draft: DraftFile, stored: list[str]) -> dict[str, Any]:
    """Return the story of a file as a working copy, and keep its photos.

    Args:
        stored: Takes the name of each file that is written on the way.
    """
    story = draft.story
    pieces = _find_pieces(draft)
    photos, differing = _keep_photos(draft, pieces, stored)
    links = _find_links(story)
    shop = _Shop(
        piece=pieces,
        photo=photos,
        link=links,
        page={
            address: (link["kind"], link["id"])
            for address, link in links.items()
            if link["kind"] in PAGE_KINDS
        },
        material=_find_materials(story),
        topic=_find_topic(story["topic"]),
    )
    content: list[Node] = []
    for node in story["body"]["content"]:
        part = _settle_part(node, shop)
        gaps = shop.take_gaps()
        if not (gaps and _is_empty_row(part)):
            content.append(part)
        content += gaps
    topic = shop.find("topic", story["topic"])
    pages: dict[tuple[str, int], dict[str, Any]] = {}
    for row in story["pages"]:
        page = shop.find("page", row["address"])
        if page is not None:
            flags = {name: row[name] for name in ("is_about", "is_on_pieces")}
            pages.setdefault(page, {"kind": page[0], "id": page[1], **flags})
    for photo in draft.photos.values():
        shop.find("piece", photo.sku)
    for name in differing:
        shop.leave_gap("details", name)
    content += [gap for gap in shop.take_gaps() if gap not in content]
    return {
        **story,
        "topic": topic,
        "piece": pieces.get(story["piece"]),
        "photo": photos.get(story["photo"]),
        "pages": list(pages.values()),
        "body": {**story["body"], "content": content},
    }


def _settle_part(node: Node, shop: _Shop) -> Node:
    """Return a part of a file as the writing screen has it, with ids for names."""
    part = dict(node)
    if "content" in node:
        children = [_settle_part(child, shop) for child in node["content"]]
        part["content"] = join_words(children)
    marks = [_settle_mark(mark, shop) for mark in node.get("marks", [])]
    if any(marks):
        part["marks"] = [mark for mark in marks if mark is not None]
    else:
        part.pop("marks", None)
    if "attrs" in node:
        part["attrs"] = _settle_attrs(node["attrs"], shop)
    return part


def _settle_mark(mark: Node, shop: _Shop) -> Node | None:
    """Return a mark, or None for a link to something that the shop does not have."""
    if mark["type"] != "link":
        return mark
    link = shop.find("link", mark.get("attrs", {}).get("address", ""))
    return {"type": "link", "attrs": link} if link else None


def _settle_attrs(attrs: Node, shop: _Shop) -> Node:
    settled = {
        name: value for name, value in attrs.items() if name not in {"skus", "address"}
    }
    for name in ("photo", "material"):
        if name in attrs:
            settled[name] = shop.find(name, attrs[name])
    if "skus" in attrs:
        found = [shop.find("piece", sku) for sku in attrs["skus"]]
        settled["ids"] = list(dict.fromkeys(pk for pk in found if pk is not None))
    if "address" in attrs:
        page = shop.find("page", attrs["address"]) or ("", None)
        settled["page"], settled["page_id"] = page
    return settled


def _is_empty_row(part: Node) -> bool:
    """Return whether a part is a row of pieces in which nothing is left."""
    names = ("ids", "page_id", "heading", "line")
    return part["type"] == "pieceRow" and not any(
        get_attr(part, name) for name in names
    )


def _list_rows(story: dict[str, Any]) -> list[Node]:
    """Return the values of each row of pieces in the story of a file."""
    parts = walk(story["body"])
    return [node.get("attrs", {}) for node in parts if node["type"] == "pieceRow"]


def _find_pieces(draft: DraftFile) -> dict[str, int]:
    """Return the id of each piece that a file names, by its SKU as it stands there."""
    skus = {
        draft.story["piece"],
        *(photo.sku for photo in draft.photos.values()),
        *(sku for row in _list_rows(draft.story) for sku in row.get("skus", [])),
    }
    variants = ProductVariant.objects.annotate(capitals=Upper("sku"))
    rows = variants.filter(capitals__in={sku.strip().upper() for sku in skus})
    exact = dict(rows.values_list("sku", "product"))
    alike = {sku.upper(): pk for sku, pk in exact.items()}
    found = {sku: exact.get(sku) or alike.get(sku.strip().upper()) for sku in skus}
    return {sku: pk for sku, pk in found.items() if pk is not None}


def _find_materials(story: dict[str, Any]) -> dict[str, int]:
    slugs = [row.get("material", "") for row in _list_rows(story)]
    values = AttributeValue.objects.filter(attribute__slug=MATERIAL, slug__in=slugs)
    return dict(values.values_list("slug", "pk"))


def _find_topic(slug: str) -> dict[str, int]:
    """Return the topic that has an address or had it, by that address."""
    topic = Topic.objects.filter(slug=slug).first() or get_moved_topic(slug=slug)
    return {slug: topic.pk} if topic else {}


def _find_links(story: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return what stands at each address in the story of a file, by that address."""
    marks = [mark for node in walk(story["body"]) for mark in node.get("marks", [])]
    addresses = {
        *(mark.get("attrs", {}).get("address", "") for mark in marks),
        *(row.get("address", "") for row in _list_rows(story)),
        *(row["address"] for row in story["pages"]),
    }
    found = {address: read_address(address=address) for address in addresses}
    return {address: link for address, link in found.items() if link is not None}


def _keep_photos(
    draft: DraftFile, pieces: dict[str, int], stored: list[str]
) -> tuple[dict[str, int], list[str]]:
    """Return the id of each photo that a file holds or names, by its name there.

    What the shop knows of a photo stays, because public stories may show it, and what
    it does not know yet is added.

    Returns:
        The ids, and the photos of which the shop knows something else than the file.
    """
    story = draft.story
    parts = [node for node in walk(story["body"]) if node["type"] == "photo"]
    named = {
        story["photo"],
        *(node.get("attrs", {}).get("photo", "") for node in parts),
    }
    photos = {
        name: DraftPhoto(file=name, content=b"", sku="", values={})
        for name in named
        if name
    } | draft.photos
    ids: dict[str, int] = {}
    differing: list[str] = []
    blank = PostPhoto()
    for name, photo in photos.items():
        values = photo.values | {"product_id": pieces.get(photo.sku)}
        kept = _find_photo(photo)
        if kept is None and photo.content:
            kept = _keep_new_photo(name, photo, values, stored)
        if kept is None:
            continue
        ids[name] = kept.pk
        given = {
            key: value for key, value in values.items() if value != getattr(blank, key)
        }
        added = {
            key: value
            for key, value in given.items()
            if getattr(kept, key) == getattr(blank, key)
        }
        if added:
            kept = describe_photo(photo=kept, values=added)
        if any(key in CREDITS and getattr(kept, key) != given[key] for key in given):
            differing.append(kept.name)
    return ids, differing


def _find_photo(photo: DraftPhoto) -> PostPhoto | None:
    """Return the photo that a file only names, or that the shop itself wrote into it.

    keep_photo knows a photo by the bytes that were sent at first, and the shop writes
    those that it stored.
    """
    rows = list(PostPhoto.objects.filter(name=photo.file))
    if not photo.content:
        return rows[0] if len(rows) == 1 else None
    return next((row for row in rows if read_photo(photo=row) == photo.content), None)


def _keep_new_photo(
    name: str, photo: DraftPhoto, values: dict[str, Any], stored: list[str]
) -> PostPhoto:
    digest = hashlib.sha256(photo.content).hexdigest()
    is_known = PostPhoto.objects.filter(digest=digest).exists()
    file = ContentFile(photo.content)
    try:
        kept = keep_photo(file=file, name=photo.file, **values)
    except (NotAPhotoError, PhotoTooSmallError, UnreadablePhotoError) as error:
        reason = f"the photo “{name}” {PHOTO_FAULTS[error.code]}"
        raise UnreadableDraftError(reason=reason) from error
    if not is_known:
        stored.append(str(kept.image.name))
    return kept


def _place(story: dict[str, Any]) -> tuple[Post, Arrival]:
    """Put a working copy beside the public story of its address, or start a story."""
    slug = story["slug"]
    holder = _lock_holder(slug) if slug else None
    if holder is None:
        planned = PostDraft.objects.filter(
            data__slug=slug, post__deleted_at__isnull=True
        )
        is_second = bool(slug) and planned.exists()
        return start_story(**story), Arrival.SECOND if is_second else Arrival.NEW
    is_free = not PostDraft.objects.filter(post=holder).exists()
    if holder.published_at is None or holder.deleted_at is not None or not is_free:
        return start_story(**story | {"slug": ""}), Arrival.SECOND
    draft = save_draft(
        post=holder,
        data=story | {"slug": holder.slug},
        version=holder.version,
        window=f"file-{uuid.uuid4().hex}",
    )
    return draft.post, Arrival.BESIDE


def _lock_holder(slug: str) -> Post | None:
    """Return the story that has an address or had it, held until the end."""
    posts = Post.objects.select_for_update(of=("self",))
    return (
        posts.filter(slug=slug).first()
        or posts.filter(old_slugs__old_slug=slug).first()
    )
