import hashlib
import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.apps import apps
from django.db import models
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Q, QuerySet

from catalog.models import Category, Product, ProductVariant
from content.models import (
    CompanyPiece,
    Hero,
    PiecePair,
    Room,
    SelectedPiece,
    Spotlight,
)
from suppliers.models import SupplierItem

Status = SupplierItem.Status
CONTENT_MODELS = (
    "catalog.Category",
    "catalog.Attribute",
    "catalog.AttributeValue",
    "catalog.ProductType",
    "catalog.ProductTypeAttribute",
    "catalog.Product",
    "catalog.ProductAttributeValue",
    "catalog.ProductVariant",
    "catalog.VariantAttributeValue",
    "catalog.CollectionGroup",
    "catalog.Collection",
    "catalog.CollectionProduct",
    "catalog.CollectionLine",
    "catalog.CollectionLineCategory",
    "catalog.CollectionLineValue",
    "catalog.SearchEntry",
    "catalog.SearchWord",
    "catalog.ProductImage",
    "catalog.SlugRedirect",
    "tagging.Tag",
    "tagging.ProductTag",
    "content.Hero",
    "content.Spotlight",
    "content.SelectedPiece",
    "content.Room",
    "content.PiecePair",
    "content.CompanyPiece",
    "content.Story",
    "content.Craft",
    "content.CraftStep",
    "content.PopularSearch",
    "content.Topic",
    "content.PostPhoto",
    "content.Post",
    "content.PostSection",
    "content.PostPage",
    "content.PostDraft",
    "content.PostVersion",
    "content.PostIssue",
    "content.JournalRedirect",
    "content.PieceCutout",
    "content.SharePicture",
    "shipping.ShippingMethod",
    "shipping.ShippingRate",
    "suppliers.Supplier",
    "suppliers.SupplierFeed",
    "suppliers.SupplierFeedRun",
    "suppliers.SupplierStock",
    "suppliers.SupplierItem",
)
HIGHLIGHT_SHAPES = {
    "categories": {
        "slug": "key",
        "heading": "text",
        "description": "long",
        "short_line": "line",
        "menu_line": "line",
        "all_label": "line",
        "note_title": "text",
        "note_text": "long",
        "image": "photo?",
        "alt": "text",
        "banner_image": "photo?",
        "banner_mobile_image": "photo?",
        "banner_alt": "text",
        "lead_sku": "sku?",
        "lead_image": "photo?",
        "lead_alt": "text",
    },
    "heroes": {
        "title": "key",
        "text": "text",
        "button_label": "label",
        "button_url": "key",
        "sku": "sku?",
        "image": "photo",
        "mobile_image": "photo",
        "alt": "text",
        "sortable_order": "order",
    },
    "spotlight": {
        "sku": "sku",
        "title": "key",
        "text": "long",
        "button_label": "label",
        "image": "photo",
        "wide_image": "photo?",
        "alt": "text",
        "detail_image": "photo?",
        "detail_alt": "text",
    },
    "selected": {
        "sku": "sku",
        "image": "photo",
        "alt": "text",
        "sortable_order": "order",
    },
    "rooms": {
        "title": "key",
        "text": "text",
        "image": "photo",
        "alt": "text",
        "sku": "sku",
        "pin_left": "percent",
        "pin_top": "percent",
        "category": "slug?",
        "collection": "slug?",
        "sortable_order": "order",
    },
    "pairs": {
        "question": "key",
        "left_sku": "sku",
        "right_sku": "sku",
        "left_image": "photo?",
        "right_image": "photo?",
        "sortable_order": "order",
    },
    "company": {
        "sku": "sku",
        "line": "text",
        "height": "percent",
        "sortable_order": "order",
    },
}


@dataclass(frozen=True, slots=True)
class ChangedItem:
    item: SupplierItem
    bundle: dict[str, Any]
    digest: str


def get_content_models() -> list[type[models.Model]]:
    """Return the models whose rows a pull copies in full.

    Never list a model with data about customers, orders or accounts in
    CONTENT_MODELS. Other tables are dumped without rows, apart from the filtered
    exports of dump_content.
    """
    return [apps.get_model(label) for label in CONTENT_MODELS]


def get_content_tables() -> list[str]:
    """Return the tables a pull copies in full.

    Covers get_content_models, their auto-created many-to-many tables and Django's
    migration table.
    """
    tables = [MigrationRecorder.Migration._meta.db_table]
    for model in get_content_models():
        tables.append(model._meta.db_table)
        links = [field.remote_field.through for field in model._meta.local_many_to_many]
        tables.extend(
            link._meta.db_table for link in links if link and link._meta.auto_created
        )
    return tables


def get_edit_counts(*, since: datetime) -> dict[str, int]:
    """Return the number of rows saved after since, per content model with any.

    Models without last_updated_at are omitted.

    Args:
        since: When the last pull finished.

    Returns:
        Plural verbose model name to row count.
    """
    counts = {}
    for model in get_content_models():
        if any(field.name == "last_updated_at" for field in model._meta.fields):
            count = model._default_manager.filter(last_updated_at__gt=since).count()
            if count:
                counts[str(model._meta.verbose_name_plural)] = count
    return counts


def get_pushable_items(
    *, skus: Sequence[str] = (), unwritten: bool = False
) -> QuerySet[SupplierItem]:
    """Return the decided items eligible for a push, in pk order.

    Args:
        skus: Restrict to these supplier SKUs, with or without a description.
        unwritten: Include accepted items whose product has no description.
    """
    items = get_bundle_items().order_by("pk")
    rejected = Q(status=Status.REJECTED, stock__isnull=True)
    accepted = Q(status=Status.ACCEPTED, stock__isnull=False)
    if skus:
        return items.filter(rejected | accepted, sku__in=skus)
    if not unwritten:
        accepted &= ~Q(stock__variant__product__description="")
    return items.filter(rejected | accepted)


def get_undecided_again_items() -> QuerySet[SupplierItem]:
    """Return undecided items that a push or pull carried before, in pk order.

    A push sends decisions only, so these reversals never reach the other installation.
    """
    return (
        get_bundle_items()
        .filter(status=Status.UNDECIDED)
        .exclude(pushed_digest="")
        .order_by("pk")
    )


def iter_changed_items(
    *, items: QuerySet[SupplierItem], unchanged: bool = False
) -> Iterator[ChangedItem]:
    """Yield the items whose bundle differs from the last one pushed or pulled.

    Args:
        items: Queryset based on get_bundle_items.
        unchanged: Also yield unchanged items.
    """
    for item in items.iterator(chunk_size=500):
        bundle = get_item_bundle(item=item)
        digest = get_bundle_digest(bundle=bundle)
        if unchanged or digest != item.pushed_digest:
            yield ChangedItem(item=item, bundle=bundle, digest=digest)


def get_bundle_items() -> QuerySet[SupplierItem]:
    """Return supplier items with the relations get_item_bundle reads preloaded."""
    return SupplierItem.objects.select_related(
        "supplier", "stock__variant__product__category"
    ).prefetch_related(
        "stock__variant__product__images",
        "stock__variant__product__attribute_values__attribute",
        "stock__variant__product__product_tags__tag",
    )


def get_item_bundle(*, item: SupplierItem) -> dict[str, Any]:
    """Return an item's decision and its product's copy as JSON-ready data.

    Rows are identified by code, slug and file name, never by id, so bundles are
    comparable between installations.

    Args:
        item: Item from get_bundle_items.

    Returns:
        The bundle; product is None while the item has no stock.
    """
    stock = item.stock
    return {
        "supplier": item.supplier.code,
        "sku": item.sku,
        "status": item.status,
        "product": (
            None if stock is None else _product_bundle(product=stock.variant.product)
        ),
    }


def get_bundle_digest(*, bundle: dict[str, Any]) -> str:
    """Return the SHA-256 hex digest of a bundle, independent of key order."""
    text = json.dumps(bundle, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _product_bundle(*, product: Product) -> dict[str, Any]:
    """Return a product's copy, values, photos and tags in a deterministic order.

    tags is left out while the product has none, so the digest of an untagged
    product is the one it had before tags existed.
    """
    images = sorted(
        product.images.all(),
        key=lambda image: (image.sortable_order, image.image.name),
    )
    tags = sorted(
        [link.tag.kind, link.tag.slug, link.tag.name, link.source]
        for link in product.product_tags.all()
    )
    return {
        "name": product.name,
        "description": product.description,
        "long_description": product.long_description,
        "writer": product.writer,
        "category": product.category.slug if product.category else None,
        "values": sorted(
            [value.attribute.slug, value.slug, value.name]
            for value in product.attribute_values.all()
        ),
        "images": [
            {
                "name": image.image.name,
                "sortable_order": image.sortable_order,
                "alt": image.alt,
                "is_styled": image.is_styled,
                "source_url": image.source_url,
                "upscaler": image.upscaler,
            }
            for image in images
        ],
        **({"tags": tags} if tags else {}),
    }


def get_highlights_bundle() -> dict[str, Any]:
    """Return what the category pages and the home page highlight, as JSON-ready data.

    Covers every category's headline, texts, menu texts, photos and lead piece, the
    active heroes and piece in focus, the selected pieces, the rooms, the active pairs
    and the pieces of Good company. Rows are identified by slug, SKU, title, question
    and file name, never by id, so bundles are comparable between installations. A
    piece is named by the SKU of its default variant. The votes for a pair stay out.

    Returns:
        The bundle; heroes is empty and spotlight is None while there is no active
        one.
    """
    categories = list(Category.objects.select_related("lead_product").order_by("slug"))
    heroes = list(Hero.objects.filter(is_active=True).order_by("title", "pk"))
    spotlight = Spotlight.objects.filter(is_active=True).first()
    selected = list(SelectedPiece.objects.all())
    rooms = list(
        Room.objects.select_related("category", "collection").order_by("title", "pk")
    )
    pairs = list(PiecePair.objects.filter(is_active=True).order_by("question", "pk"))
    company = list(CompanyPiece.objects.all())
    spotlights = [] if spotlight is None else [spotlight]
    rows = [*heroes, *selected, *rooms, *company, *spotlights]
    skus = get_product_skus(
        product_ids=[
            *(row.product_id for row in rows),
            *(category.lead_product_id for category in categories),
            *(pair.left_id for pair in pairs),
            *(pair.right_id for pair in pairs),
        ]
    )
    return {
        "categories": [
            {
                "slug": category.slug,
                "heading": category.heading,
                "description": category.description,
                "short_line": category.short_line,
                "menu_line": category.menu_line,
                "all_label": category.all_label,
                "note_title": category.note_title,
                "note_text": category.note_text,
                "image": category.image.name or "",
                "alt": category.alt,
                "banner_image": category.banner_image.name or "",
                "banner_mobile_image": category.banner_mobile_image.name or "",
                "banner_alt": category.banner_alt,
                "lead_sku": skus.get(category.lead_product_id),
                "lead_image": category.lead_image.name or "",
                "lead_alt": category.lead_alt,
            }
            for category in categories
        ],
        "heroes": [
            {
                "title": hero.title,
                "text": hero.text,
                "button_label": hero.button_label,
                "button_url": hero.button_url,
                "sku": skus.get(hero.product_id),
                "image": hero.image.name,
                "mobile_image": hero.mobile_image.name,
                "alt": hero.alt,
                "sortable_order": hero.sortable_order,
            }
            for hero in heroes
        ],
        "spotlight": spotlight
        and {
            "sku": skus.get(spotlight.product_id),
            "title": spotlight.title,
            "text": spotlight.text,
            "button_label": spotlight.button_label,
            "image": spotlight.image.name,
            "wide_image": spotlight.wide_image.name or "",
            "alt": spotlight.alt,
            "detail_image": spotlight.detail_image.name or "",
            "detail_alt": spotlight.detail_alt,
        },
        "selected": [
            {
                "sku": skus.get(piece.product_id),
                "image": piece.image.name,
                "alt": piece.alt,
                "sortable_order": piece.sortable_order,
            }
            for piece in sorted(
                selected, key=lambda piece: skus.get(piece.product_id, "")
            )
        ],
        "rooms": [
            {
                "title": room.title,
                "text": room.text,
                "image": room.image.name,
                "alt": room.alt,
                "sku": skus.get(room.product_id),
                "pin_left": room.pin_left,
                "pin_top": room.pin_top,
                "category": room.category.slug if room.category else None,
                "collection": room.collection.slug if room.collection else None,
                "sortable_order": room.sortable_order,
            }
            for room in rooms
        ],
        "pairs": [
            {
                "question": pair.question,
                "left_sku": skus.get(pair.left_id),
                "right_sku": skus.get(pair.right_id),
                "left_image": pair.left_image.name or "",
                "right_image": pair.right_image.name or "",
                "sortable_order": pair.sortable_order,
            }
            for pair in pairs
        ],
        "company": [
            {
                "sku": skus.get(piece.product_id),
                "line": piece.line,
                "height": piece.height,
                "sortable_order": piece.sortable_order,
            }
            for piece in sorted(
                company, key=lambda piece: skus.get(piece.product_id, "")
            )
        ],
    }


def get_product_skus(*, product_ids: Iterable[int | None]) -> dict[int, str]:
    """Return the SKU that names each product in a highlights bundle.

    That is its default variant's, or its first variant's while it has no default.

    Args:
        product_ids: Product ids; None entries are skipped.
    """
    variants = ProductVariant.objects.filter(
        product_id__in={pk for pk in product_ids if pk is not None}
    ).order_by("is_default", "-sortable_order", "-pk")
    return {variant.product_id: variant.sku for variant in variants}


def get_highlight_photos(*, bundle: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Return every photo a highlights bundle names.

    Returns:
        Section, field and storage name per photo; empty fields are left out.
    """
    photos = []
    for section, shape in HIGHLIGHT_SHAPES.items():
        fields = [name for name, kind in shape.items() if kind.startswith("photo")]
        rows = bundle[section]
        if isinstance(rows, dict):
            rows = [rows]
        photos.extend(
            (section, field, row[field])
            for row in rows or []
            for field in fields
            if row[field]
        )
    return photos


def get_highlight_differences(
    *, source: dict[str, Any], target: dict[str, Any]
) -> list[str]:
    """Return what a push of source would change in target, one line per row.

    A category only target has is left out, as are the heroes or the piece in focus
    while source has none: a push leaves those alone. Any other row only target has is
    listed, because a push switches a hero or a pair off and removes a selected piece, a
    room or a piece of Good company.

    Args:
        source: Bundle of the sending side, from get_highlights_bundle.
        target: Bundle of the receiving side.

    Returns:
        Lines such as "category garden: heading, banner_image"; empty when a push
        would change nothing.
    """
    lines = []
    theirs = {row["slug"]: row for row in target["categories"]}
    for row in source["categories"]:
        lines.extend(
            _row_difference(f"category {row['slug']}", row, theirs.get(row["slug"]))
        )
    if source["heroes"]:
        lines.extend(
            _list_difference(
                "hero", "title", source["heroes"], target["heroes"], "switched off"
            )
        )
    if source["spotlight"] is not None:
        lines.extend(
            _row_difference("piece in focus", source["spotlight"], target["spotlight"])
        )
    for section, label, key, fate in (
        ("selected", "selected piece", "sku", "removed"),
        ("rooms", "room", "title", "removed"),
        ("pairs", "pair", "question", "switched off"),
        ("company", "piece of Good company", "sku", "removed"),
    ):
        lines.extend(
            _list_difference(label, key, source[section], target[section], fate)
        )
    return lines


def _list_difference(
    label: str,
    key: str,
    rows: list[dict[str, Any]],
    others: list[dict[str, Any]],
    fate: str,
) -> list[str]:
    """Return the lines for rows matched to others by key.

    A row of others that rows lacks gets a line saying it is to be fate.
    """
    theirs = {row[key]: row for row in others}
    ours = {row[key] for row in rows}
    lines = []
    for row in rows:
        lines.extend(_row_difference(f"{label} {row[key]}", row, theirs.get(row[key])))
    lines.extend(
        f"{label} {name}: only on the other side, to be {fate}"
        for name in theirs
        if name not in ours
    )
    return lines


def _row_difference(
    label: str, row: dict[str, Any], other: dict[str, Any] | None
) -> list[str]:
    """Return the line naming the fields of row that other holds differently."""
    if other is None:
        return [f"{label}: not on the other side"]
    fields = [name for name, value in row.items() if other.get(name) != value]
    return [f"{label}: {', '.join(fields)}"] if fields else []
