import base64
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from itertools import count
from pathlib import PurePath
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

from django.conf import settings
from django.db.models import Q
from django.urls import Resolver404, resolve
from django.utils.text import slugify

from catalog.models import (
    AttributeValue,
    CollectionGroup,
    ProductVariant,
    SlugRedirect,
)
from content.conversion import LINKED, to_link
from content.documents import STORY, Node, get_attr, list_links, walk
from content.draft_file import FORMAT, LARGEST_FILE, PHOTO, VALUES, VERSION
from content.models import JournalRedirect, Post, PostDraft, PostPhoto, Topic
from content.selectors.writing import get_working_copy

ROOM_FOR_WORDS = 1024 * 1024

type Key = tuple[str, int | None]


@dataclass(frozen=True, slots=True)
class _Names:
    """What a file calls the things that a story knows by their id."""

    skus: dict[int, str]
    addresses: dict[Key, str]
    materials: dict[int, str]
    photos: dict[int, str]


def get_draft_file(*, post: Post) -> dict[str, Any]:
    """Return the working copy of a story in the form that bring_in_draft reads.

    A piece stands in it by its SKU, a page and a story by their address, because
    another copy of the shop numbers them differently. A thing that the shop no longer
    has leaves its place empty. Photos stand in it whole until LARGEST_FILE is reached.
    The rest are only named, which is enough for the shop that has them.
    """
    data = get_working_copy(post=post)
    parts = list(walk(data["body"]))
    rows = [node for node in parts if node["type"] == "pieceRow"]
    shown = [get_attr(node, "photo") for node in parts if node["type"] == "photo"]
    found = PostPhoto.objects.in_bulk([pk for pk in (data["photo"], *shown) if pk])
    photos = [found[pk] for pk in dict.fromkeys((data["photo"], *shown)) if pk in found]
    links = list_links(document=data["body"])
    names = _Names(
        skus=_read_skus(
            [
                data["piece"],
                *(pk for row in rows for pk in get_attr(row, "ids")),
                *(photo.product_id for photo in photos),
            ]
        ),
        addresses=_read_addresses(
            [*links, *((row["kind"], row["id"]) for row in data["pages"])]
        ),
        materials=dict(
            AttributeValue.objects.filter(
                pk__in=[get_attr(row, "material") for row in rows]
            ).values_list("pk", "slug")
        ),
        photos=_name_photos(photos),
    )
    return {
        "format": FORMAT,
        "version": VERSION,
        "story": _write_story(data, names),
        "photos": _write_photos(photos, names),
    }


def read_address(*, address: str) -> dict[str, Any] | None:
    """Return an address as the values of a link, None when the shop has no such page.

    The former address of a thing leads to the thing, and the address that a draft is
    going to have leads to the draft. An address of another site is taken as it is.
    """
    as_typed = {"kind": "address", "id": None, "address": address}
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    if not parts.path or not _is_own(parts):
        return as_typed
    own = {**as_typed, "address": urlunsplit(parts._replace(scheme="", netloc=""))}
    match parts.path.strip("/").split("/"):
        case ["collections", slug]:
            is_there = CollectionGroup.objects.filter(slug=slug).exists()
        case ["blog", "topic", slug]:
            topics = Topic.objects.filter(Q(slug=slug) | Q(old_slugs__old_slug=slug))
            is_there = topics.exists()
        case [step, slug] if step in LINKED and _opens(parts.path, slug=slug):
            pk = to_link(address=f"/{step}/{slug}/")["id"] or _find_moved(step, slug)
            if pk is not None and not (parts.query or parts.fragment):
                return {"kind": LINKED[step][0], "id": pk, "address": ""}
            is_there = pk is not None
        case _:
            is_there = _opens(parts.path)
    return own if is_there else None


def read_photo(*, photo: PostPhoto) -> bytes:
    """Return the file of a photo, or nothing when it is missing."""
    try:
        with photo.image.open("rb") as file:
            return file.read()
    except OSError:
        return b""


def _is_own(parts: SplitResult) -> bool:
    """Return whether an address is one of this shop, written with its host or not."""
    if not parts.scheme and not parts.netloc:
        return True
    own = urlsplit(settings.SITE_URL).netloc
    return parts.netloc.removeprefix("www.") == own.removeprefix("www.")


def _opens(path: str, **values: str) -> bool:
    """Return whether the shop has a view for a path, one that takes these values."""
    for name in (path, f"{path}/"):
        with suppress(Resolver404):
            return resolve(name).kwargs.items() >= values.items()
    return False


def _find_moved(step: str, slug: str) -> int | None:
    """Return the id of what had an address before, or of the draft that plans it."""
    if step == "blog":
        old = JournalRedirect.objects.filter(old_slug=slug, post__isnull=False)
        planned = PostDraft.objects.filter(
            data__slug=slug, post__deleted_at__isnull=True
        )
        return (
            old.values_list("post", flat=True).first()
            or planned.values_list("post", flat=True).first()
        )
    if step == "collection":
        return None
    moved = SlugRedirect.objects.filter(old_slug=slug, **{f"{step}__isnull": False})
    return moved.values_list(step, flat=True).first()


def _read_skus(ids: Iterable[int | None]) -> dict[int, str]:
    """Return the SKU that names each piece: that of its default variant."""
    variants = ProductVariant.objects.filter(
        product__in={pk for pk in ids if pk is not None}
    )
    return dict(
        variants.order_by("is_default", "-sortable_order", "-pk").values_list(
            "product", "sku"
        )
    )


def _read_addresses(keys: Iterable[Key]) -> dict[Key, str]:
    """Return the address of each piece, page and story.

    A story that was never public has the address that its draft plans, as long as that
    leads to it.
    """
    keys = set(keys)
    addresses: dict[Key, str] = {}
    for step, (kind, model) in LINKED.items():
        rows = model._default_manager.filter(
            pk__in=[pk for name, pk in keys if name == kind]
        )
        addresses |= {
            (kind, pk): f"/{step}/{slug}/"
            for pk, slug in rows.values_list("pk", "slug")
        }
    drafts = PostDraft.objects.filter(
        post__in=[pk for name, pk in keys if name == "story"],
        post__published_at__isnull=True,
    )
    for draft in drafts:
        planned = f"/blog/{draft.data['slug']}/"
        link = read_address(address=planned) if draft.data["slug"] else None
        if link and link["id"] == draft.post_id:
            addresses["story", draft.post_id] = planned
    return addresses


def _name_photos(photos: Iterable[PostPhoto]) -> dict[int, str]:
    """Return a short name of its own for each photo, from the name of its file."""
    names: dict[int, str] = {}
    for photo in photos:
        base = slugify(PurePath(photo.name).stem) or "photo"
        options = (base if number == 1 else f"{base}-{number}" for number in count(1))
        names[photo.pk] = next(name for name in options if name not in names.values())
    return names


def _write_story(data: dict[str, Any], names: _Names) -> dict[str, Any]:
    story = {name: data[name] for name in STORY}
    for name in ("sources", "facts"):
        keys = STORY[name]["of"]
        story[name] = [{key: row[key] for key in keys} for row in data[name]]
    topic = Topic.objects.filter(pk=data["topic"]).first()
    story["topic"] = topic.slug if topic else ""
    story["piece"] = names.skus.get(data["piece"], "")
    story["photo"] = names.photos.get(data["photo"], "")
    story["pages"] = [
        {
            "address": names.addresses[row["kind"], row["id"]],
            "is_about": row["is_about"],
            "is_on_pieces": row["is_on_pieces"],
        }
        for row in data["pages"]
        if (row["kind"], row["id"]) in names.addresses
    ]
    story["body"] = _write_part(data["body"], names)
    return story


def _write_part(node: Node, names: _Names) -> Node:
    """Return a part with names in place of ids, in the order in which one reads it."""
    part: Node = {"type": node["type"]}
    if "attrs" in node:
        part["attrs"] = _write_attrs(node, names)
    if "text" in node:
        part["text"] = node["text"]
    if "marks" in node:
        part["marks"] = [_write_mark(mark, names) for mark in node["marks"]]
    if "content" in node:
        part["content"] = [_write_part(child, names) for child in node["content"]]
    return part


def _write_attrs(node: Node, names: _Names) -> dict[str, Any]:
    attrs = dict(node["attrs"])
    if node["type"] == "photo" and "photo" in attrs:
        attrs["photo"] = names.photos.get(attrs["photo"], "")
    if node["type"] == "pieceRow":
        if "ids" in attrs:
            ids = attrs["ids"]
            attrs["skus"] = [names.skus[pk] for pk in ids if pk in names.skus]
        if "page_id" in attrs:
            key = (get_attr(node, "page"), attrs["page_id"])
            attrs["address"] = names.addresses.get(key, "")
        if "material" in attrs:
            attrs["material"] = names.materials.get(attrs["material"], "")
    return {name: attrs[name] for name in VALUES[node["type"]] if name in attrs}


def _write_mark(mark: Node, names: _Names) -> Node:
    if mark["type"] != "link":
        return mark
    key = (get_attr(mark, "kind"), get_attr(mark, "id"))
    is_typed = key[0] == "address"
    address = get_attr(mark, "address") if is_typed else names.addresses.get(key, "")
    return {"type": "link", "attrs": {"address": address}}


def _write_photos(
    photos: Iterable[PostPhoto], names: _Names
) -> dict[str, dict[str, Any]]:
    """Return the photos by their name in the file, with what is known of each."""
    room = LARGEST_FILE - ROOM_FOR_WORDS
    rows = {}
    for photo in photos:
        data = base64.b64encode(read_photo(photo=photo)).decode()
        if len(data) > room:
            data = ""
        room -= len(data)
        day = photo.licence_read_on
        values = {
            "file": photo.name,
            "piece": names.skus.get(photo.product_id, ""),
            "licence_read_on": day.isoformat() if day else "",
            "data": data,
        }
        rows[names.photos[photo.pk]] = {
            name: values[name] if name in values else getattr(photo, name)
            for name in PHOTO
        }
    return rows
