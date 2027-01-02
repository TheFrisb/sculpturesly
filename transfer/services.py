import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from secrets import token_hex
from typing import Any

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Case, F, When
from django.utils import timezone
from PIL import Image

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    Product,
    ProductImage,
    ProductVariant,
)
from catalog.selectors import list_product_attributes
from catalog.services import (
    ProductCopy,
    make_value_collections,
    replace_product_copy,
    set_product_attribute_values,
)
from catalog.tasks import generate_product_image_renditions_task
from common.images import generate_renditions
from common.tasks import enqueue_on_commit
from content.models import (
    CompanyPiece,
    Hero,
    PiecePair,
    Room,
    SelectedPiece,
    Spotlight,
)
from content.services import prepare_figures
from suppliers.models import (
    SupplierFeed,
    SupplierItem,
    SupplierStock,
)
from suppliers.selectors import is_feed_import_running
from suppliers.services import review_items
from suppliers.tasks import import_supplier_feed_task
from tagging.models import ProductTag, Tag
from tagging.services import replace_product_tags
from transfer import tasks
from transfer.exceptions import (
    FeedImportRunningError,
    InvalidBundleError,
    InvalidPhotoError,
    MissingPhotosError,
    UnknownItemError,
)
from transfer.remote import RemoteError, send_highlights, send_item, send_photo
from transfer.selectors import (
    HIGHLIGHT_SHAPES,
    ChangedItem,
    get_bundle_digest,
    get_bundle_items,
    get_highlight_differences,
    get_highlight_photos,
    get_highlights_bundle,
    get_item_bundle,
    get_product_skus,
    iter_changed_items,
)

logger = logging.getLogger(__name__)

Status = SupplierItem.Status
APPLIED = "applied"
KEPT = "kept"
PUSH_SENT = "sent"
PUSH_INCOMPLETE = "incomplete"
PUSH_UNKNOWN = "unknown"
PUSH_FAILED = "failed"
PHOTO_MAX_BYTES = 20 * 1024 * 1024
PHOTO_MAX_EDGE = 2048
PHOTO_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}


def _folder(model: type[Any]) -> str:
    """Return the storage folder image_upload_to gives the photos of model."""
    return f"{model._meta.app_label}/{model._meta.model_name}"


PHOTO_FIELDS = ("sortable_order", "alt", "is_styled", "source_url", "upscaler")
HIGHLIGHT_MODELS: dict[str, type[Any]] = {
    "categories": Category,
    "heroes": Hero,
    "spotlight": Spotlight,
    "selected": SelectedPiece,
    "rooms": Room,
    "pairs": PiecePair,
}
PHOTO_EDGES = {
    _folder(model): 2560 if model is Hero else PHOTO_MAX_EDGE
    for model in (ProductImage, *HIGHLIGHT_MODELS.values())
}
STORED_NAME = re.compile(
    r"(?P<folder>[a-z]+/[a-z]+)/[0-9a-f]{32}"
    rf"({'|'.join(map(re.escape, PHOTO_FORMATS))})"
)
PAIR_SIDES = ("left_sku", "right_sku")
PAIR_FIELDS = ("left_image", "right_image", "sortable_order")
HIGHLIGHT_KEYS = {
    "categories": "slug",
    "heroes": "title",
    "selected": "sku",
    "rooms": "title",
    "pairs": "question",
    "company": "sku",
}
FEED_MAX_BYTES = 50 * 1024 * 1024
BATCH_SIZE = 500
TEXT_LIMIT = 255
LABEL_LIMIT = 60
LINE_LIMIT = 100
LONG_LIMIT = 20_000
WRITER_LIMIT = 50
URL_LIMIT = 500
SKU_LIMIT = 64
DIGEST_LIMIT = 64
TAG_LIMIT = 80
TAG_SLUG = re.compile(r"[-a-zA-Z0-9_]+")


@dataclass(frozen=True, slots=True)
class PlannedHighlights:
    """What applying a pushed highlights bundle leaves on this side.

    bundle holds the rows as they will read here afterwards: without the categories
    and pieces this side lacks, and with each piece under this side's SKU for it.
    notes lists what was left out. differences lists the rows that change, from
    get_highlight_differences; empty when this side already matches.
    """

    bundle: dict[str, Any]
    notes: list[str]
    differences: list[str]


@dataclass(frozen=True, slots=True)
class AppliedBundle:
    """Outcome of applying a pushed bundle.

    result is APPLIED or KEPT. complete is False when a category or attribute in the
    bundle does not exist here and was skipped. notes lists what was kept or skipped.
    digest is that of the local copy after applying, which the sender uses as the base
    of its next push; empty unless result is APPLIED.
    """

    result: str
    complete: bool
    notes: list[str]
    digest: str = ""


def apply_item_bundle(*, bundle: dict[str, Any], force: bool = False) -> AppliedBundle:
    """Apply a pushed bundle to the supplier item it names.

    A rejection applies only to an item without a product. An acceptance creates the
    unpublished product if needed, then writes the bundle's copy, photos and tags. An
    item changed locally since the sender's base is kept unless force is set.
    Publishes nothing and deletes no product or file; photos and tags absent from the
    bundle are removed from the product. The item is row-locked throughout.

    Args:
        bundle: Data shaped by get_item_bundle, plus the digest of the copy it is
            based on under "base" when the sender knows it.
        force: Overwrite copy and photos changed locally.

    Raises:
        InvalidBundleError: when the bundle is malformed.
        UnknownItemError: when the supplier item does not exist here.
        MissingPhotosError: when a photo file the bundle names is not in storage.
        BusinessError: when accepting the item or writing its attribute values
            breaks a rule, e.g. ItemHasNoFeedError or RequiredAttributeMissingError.
        IntegrityError: when another request takes the product's new slug meanwhile.
    """
    _check_bundle(bundle)
    with transaction.atomic():
        locked = (
            SupplierItem.objects.select_for_update(of=("self",))
            .filter(supplier__code=bundle["supplier"], sku=bundle["sku"])
            .first()
        )
        if locked is None:
            raise UnknownItemError(supplier=bundle["supplier"], sku=bundle["sku"])
        item = get_bundle_items().get(pk=locked.pk)
        rejected = bundle["status"] == Status.REJECTED
        if rejected and item.stock_id is not None:
            applied = _kept(
                "the receiving side has its product; delete that there first"
            )
        elif not force and _changed_here(item=item, bundle=bundle):
            applied = _kept(
                "it was changed on the receiving side; --force replaces that"
            )
        elif rejected:
            review_items(items=[item], status=Status.REJECTED)
            applied = AppliedBundle(result=APPLIED, complete=True, notes=[])
        else:
            applied = _accept(item=item, data=bundle["product"])
        if applied.result == APPLIED:
            item = get_bundle_items().get(pk=locked.pk)
            digest = get_bundle_digest(bundle=get_item_bundle(item=item))
            SupplierItem.objects.filter(pk=locked.pk).update(pushed_digest=digest)
            applied = replace(applied, digest=digest)
    logger.info(
        "Pushed item %s %s (%s) %s%s",
        bundle["supplier"],
        bundle["sku"],
        bundle["status"],
        applied.result,
        f": {'; '.join(applied.notes)}" if applied.notes else "",
    )
    return applied


def store_photo(*, name: str, content: bytes) -> bool:
    """Store a pushed photo unmodified under its given name.

    Takes the photos of products and of the rows a highlights push carries: the
    folders of PHOTO_EDGES. Written to a temporary file and renamed, so a partial
    file never has the final name.

    Args:
        name: Storage name of the photo, as generated by image_upload_to.
        content: The whole file.

    Returns:
        Whether the file was written; False when the name already exists.

    Raises:
        InvalidPhotoError: when the name is not in one of those folders, or the
            content is unreadable, does not match the extension or has a side over
            the folder's limit in PHOTO_EDGES.
    """
    named = STORED_NAME.fullmatch(name)
    if named is None or named["folder"] not in PHOTO_EDGES:
        raise InvalidPhotoError(reason="its name is not one a push sends")
    edge = PHOTO_EDGES[named["folder"]]
    if default_storage.exists(name):
        return False
    try:
        with Image.open(BytesIO(content)) as photo:
            if photo.format != PHOTO_FORMATS[Path(name).suffix]:
                raise InvalidPhotoError(reason="it is not the image its name says")
            if max(photo.size) > edge:
                raise InvalidPhotoError(reason=f"it is larger than {edge} pixels")
            photo.load()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidPhotoError(reason="it is not a readable image") from exc
    path = Path(default_storage.path(name))
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.part")
    part.write_bytes(content)
    part.replace(path)
    return True


def push_item(*, change: ChangedItem, force: bool = False) -> tuple[str, str]:
    """Send one changed item to the other installation and record the resulting digests.

    A partially applied item updates base_digest only, so the next push sends it again.

    Args:
        change: Item with its bundle and digest, from iter_changed_items.
        force: Overwrite copy and photos changed on the remote side.

    Returns:
        The outcome and a note for display. The outcome is sent, incomplete, kept
        (the remote side kept its own copy), unknown (no such item there) or failed.
    """
    try:
        answer = _send_bundle(
            bundle=change.bundle, base=change.item.base_digest, force=force
        )
    except RemoteError as exc:
        if exc.code == "unknown_item":
            return PUSH_UNKNOWN, "(not on the other side)"
        return PUSH_FAILED, f"({exc})"
    except OSError as exc:
        return PUSH_FAILED, f"({type(exc).__name__}: {exc})"
    notes = "; ".join(answer.get("notes", []))
    note = f"({notes})" if notes else ""
    if answer.get("result") == KEPT:
        return KEPT, note
    remembered = {"base_digest": answer.get("digest", "")}
    if answer.get("complete"):
        remembered["pushed_digest"] = change.digest
    SupplierItem.objects.filter(pk=change.item.pk).update(**remembered)
    return PUSH_SENT if answer.get("complete") else PUSH_INCOMPLETE, note


def _send_bundle(*, bundle: dict[str, Any], base: str, force: bool) -> dict[str, Any]:
    """Send the bundle, and resend it after uploading any photos reported missing.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
        OSError: when a local photo file cannot be read.
    """
    try:
        return send_item(bundle=bundle, base=base, force=force)
    except RemoteError as exc:
        product = bundle["product"] or {}
        names = [row["name"] for row in product.get("images", [])]
        _send_missing_photos(refusal=exc, names=names)
    return send_item(bundle=bundle, base=base, force=force)


def _send_missing_photos(*, refusal: RemoteError, names: Iterable[str]) -> None:
    """Upload the photos among names that the other side refused a bundle for.

    Raises:
        RemoteError: the refusal itself when it is about anything else, or when an
            upload is refused or the remote side is unreachable.
        OSError: when a local photo file cannot be read.
    """
    if refusal.code != "missing_photos":
        raise refusal
    for name in sorted(set(names).intersection(refusal.data.get("missing", []))):
        with default_storage.open(name, "rb") as file:
            send_photo(name=name, content=file.read())


def plan_highlights(*, bundle: dict[str, Any]) -> PlannedHighlights:
    """Work out what a pushed highlights bundle would change here; write nothing.

    Args:
        bundle: Data shaped by get_highlights_bundle on the sending side.

    Raises:
        InvalidBundleError: when the bundle is malformed.
        MissingPhotosError: when a photo file the bundle names is not in storage.
    """
    _check_highlights(bundle)
    present = get_highlights_bundle()
    rows, notes = _receivable(bundle, present=present)
    _check_photos(name for _, _, name in get_highlight_photos(bundle=rows))
    differences = get_highlight_differences(source=rows, target=present)
    return PlannedHighlights(bundle=rows, notes=notes, differences=differences)


def queue_highlights(*, bundle: dict[str, Any]) -> PlannedHighlights:
    """Check a pushed highlights bundle and queue apply_highlights for it.

    Nothing is queued when this side already reads as the bundle says.

    Raises:
        InvalidBundleError: when the bundle is malformed.
        MissingPhotosError: when a photo file the bundle names is not in storage.
    """
    planned = plan_highlights(bundle=bundle)
    if planned.differences:
        tasks.apply_highlights_task.enqueue(bundle=bundle)
        logger.info(
            "Pushed highlights queued, %s rows differ", len(planned.differences)
        )
    return planned


def apply_highlights(*, bundle: dict[str, Any]) -> PlannedHighlights:
    """Make the category pages and the home page here read as a pushed bundle says.

    Writes every category's headline, texts, photos and lead piece, the active
    heroes and piece in focus, the selected pieces and the rooms; edits made here to
    those rows are replaced. The renditions of every photo are made first and the
    rows are then written in one transaction, so a page never names a photo without
    them. An active hero the bundle lacks is switched off, unless the bundle has no
    hero at all. Selected pieces and rooms the bundle lacks are removed; no file is
    deleted. A category or piece this side lacks is left out and noted.

    Args:
        bundle: Data shaped by get_highlights_bundle on the sending side.

    Returns:
        What was planned before writing: the rows, the notes and what differed.

    Raises:
        InvalidBundleError: when the bundle is malformed.
        MissingPhotosError: when a photo file the bundle names is not in storage.
        OSError: when a stored photo is not a readable image.
    """
    planned = plan_highlights(bundle=bundle)
    for section, field, name in get_highlight_photos(bundle=planned.bundle):
        model = HIGHLIGHT_MODELS[section]
        generate_renditions(instance=model(**{field: name}), source=field)
    with transaction.atomic():
        rows, _ = _receivable(bundle)
        _write_highlights(rows)
    logger.info(
        "Pushed highlights applied, %s rows differed: %s",
        len(planned.differences),
        "; ".join([*planned.differences, *planned.notes]),
    )
    return planned


def push_highlights(*, bundle: dict[str, Any]) -> dict[str, Any]:
    """Send the highlights bundle to the other installation, with the photos it lacks.

    Args:
        bundle: Data from get_highlights_bundle.

    Returns:
        The decoded answer: queued, notes and planned, the rows as the other side
        will hold them once its worker has applied the bundle.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
        OSError: when a local photo file cannot be read.
    """
    try:
        return send_highlights(bundle=bundle)
    except RemoteError as exc:
        names = [name for _, _, name in get_highlight_photos(bundle=bundle)]
        _send_missing_photos(refusal=exc, names=names)
    return send_highlights(bundle=bundle)


def queue_feed_import(
    *, feed: SupplierFeed, content: bytes, force: bool = False
) -> None:
    """Store a pushed feed file outside media and queue its import.

    Raises:
        FeedImportRunningError: when an import of the feed is in progress.
    """
    if is_feed_import_running(feed=feed):
        raise FeedImportRunningError(feed=feed)
    root = Path(settings.TRANSFER_FEED_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{timezone.now():%Y%m%dT%H%M%S}-{feed.slug}-{token_hex(4)}.xml"
    try:
        path.write_bytes(content)
        import_supplier_feed_task.enqueue(feed_id=feed.pk, path=str(path), force=force)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    logger.info("Pushed feed file for %s queued for import: %s", feed.slug, path.name)


def settle_pulled_content(*, originals: dict[str, str]) -> None:
    """Adjust pulled rows to a database without production's orders.

    Releases all allocated stock and lowers its quantity to feed_quantity where that is
    less. Sets every supplier item's pushed and base digests to its current bundle, so
    that a later push sends only local changes and production can detect its own.

    Args:
        originals: Shown photo's storage name to that of its original. Restored from
            the local database because a push never sends originals.
    """
    with transaction.atomic():
        SupplierStock.objects.filter(quantity_allocated__gt=0).update(
            quantity=Case(
                When(feed_quantity__lt=F("quantity"), then=F("feed_quantity")),
                default=F("quantity"),
            ),
            quantity_allocated=0,
        )
        photos = list(ProductImage.objects.filter(original="", image__in=originals))
        for photo in photos:
            photo.original = originals[str(photo.image.name)]
        ProductImage.objects.bulk_update(photos, ["original"], batch_size=BATCH_SIZE)
        items = []
        for change in iter_changed_items(items=get_bundle_items(), unchanged=True):
            change.item.pushed_digest = change.digest
            change.item.base_digest = change.digest
            items.append(change.item)
        SupplierItem.objects.bulk_update(
            items, ["pushed_digest", "base_digest"], batch_size=BATCH_SIZE
        )


def _kept(note: str) -> AppliedBundle:
    return AppliedBundle(result=KEPT, complete=True, notes=[note])


def _changed_here(*, item: SupplierItem, bundle: dict[str, Any]) -> bool:
    """Return whether the local copy differs from the one the sender last saw.

    With a base, the local copy must match it or the bundle itself, which covers a push
    whose response was lost. Without one, an item with a product must match
    pushed_digest.
    """
    digest = get_bundle_digest(bundle=get_item_bundle(item=item))
    base = bundle.get("base", "")
    if not base:
        return item.stock_id is not None and digest != item.pushed_digest
    carried = {key: value for key, value in bundle.items() if key != "base"}
    return digest not in (base, get_bundle_digest(bundle=carried))


def _accept(*, item: SupplierItem, data: dict[str, Any]) -> AppliedBundle:
    """Accept the item and write the bundle's photos, copy and tags to its product.

    Raises:
        MissingPhotosError: before anything is written.
    """
    _check_photos(row["name"] for row in data["images"])
    if item.stock_id is None or item.status != Status.ACCEPTED:
        item = review_items(
            items=[item], status=Status.ACCEPTED, download_photos=False
        )[0]
    product = item.stock.variant.product
    notes: list[str] = []
    category = _category(slug=data["category"], notes=notes)
    values = _values(product=product, rows=data["values"], notes=notes)
    complete = not notes
    _mirror_photos(product=product, rows=data["images"])
    product = replace_product_copy(
        product=product,
        image=None,
        copy=ProductCopy(
            name=data["name"],
            description=data["description"],
            long_description=data["long_description"],
            alt="",
            category=category,
            values=values,
            facts={},
        ),
        writer=data["writer"],
        force=True,
    )
    if set(product.attribute_values.all()) != set(values):
        set_product_attribute_values(product=product, values=values)
    replace_product_tags(
        product=product, rows=[tuple(row) for row in data.get("tags", [])]
    )
    if product.name != data["name"]:
        notes.append("its name was kept, because the product was published")
    return AppliedBundle(result=APPLIED, complete=complete, notes=notes)


def _check_photos(names: Iterable[str]) -> None:
    """Raise MissingPhotosError unless every named photo file is in storage."""
    missing = sorted(name for name in set(names) if not default_storage.exists(name))
    if missing:
        raise MissingPhotosError(names=missing)


def _category(*, slug: str | None, notes: list[str]) -> Category | None:
    """Return the category with the slug, adding a note when it does not exist."""
    if slug is None:
        return None
    category = Category.objects.filter(slug=slug).first()
    if category is None:
        notes.append(f"category {slug} is missing on the receiving side")
    return category


def _values(
    *, product: Product, rows: list[list[str]], notes: list[str]
) -> list[AttributeValue]:
    """Return the attribute values the rows name, creating missing ones.

    A value made here gets its page, as one made in the admin does. Rows whose attribute
    is not a product attribute of the product type are skipped and noted.
    """
    attributes = {
        attribute.slug: attribute
        for attribute in list_product_attributes(
            product_type_id=product.product_type_id
        )
    }
    values = []
    known = {
        (value.attribute_id, value.slug): value
        for value in AttributeValue.objects.filter(
            attribute__in=attributes.values(), slug__in={row[1] for row in rows}
        )
    }
    for attribute_slug, value_slug, name in rows:
        attribute = attributes.get(attribute_slug)
        if attribute is None:
            note = f"attribute {attribute_slug} is missing on the receiving side"
            if note not in notes:
                notes.append(note)
            continue
        value, created = known.get((attribute.pk, value_slug)), False
        if value is None:
            value, created = AttributeValue.objects.get_or_create(
                attribute=attribute, slug=value_slug, defaults={"name": name}
            )
        if created:
            make_value_collections(attribute=attribute, values=[value])
        values.append(value)
    return values


def _mirror_photos(*, product: Product, rows: list[dict[str, Any]]) -> None:
    """Sync the product's photo rows to the listed ones, matched by file name.

    Bypasses imagekit's save signal and queues renditions for new rows instead. Deletes
    rows that are not listed but keeps their files.
    """
    photos = ProductImage.objects.filter(product=product)
    current = {photo.image.name: photo for photo in photos}
    photos.exclude(image__in=[row["name"] for row in rows]).delete()
    now = timezone.now()
    new = []
    for row in rows:
        fields = {name: row[name] for name in PHOTO_FIELDS}
        photo = current.get(row["name"])
        if photo is None:
            new.append(ProductImage(product=product, image=row["name"], **fields))
        else:
            ProductImage.objects.filter(pk=photo.pk).update(
                **fields, last_updated_at=now
            )
    for photo in ProductImage.objects.bulk_create(new):
        enqueue_on_commit(generate_product_image_renditions_task, image_id=photo.pk)


def _receivable(
    bundle: dict[str, Any], *, present: dict[str, Any] | None = None
) -> tuple[dict[str, Any], list[str]]:
    """Return a checked highlights bundle as this side can hold it, with notes.

    Pieces are renamed to this side's SKU for them. A category this side lacks is
    dropped. A lead piece or a hero's piece it lacks is cleared, the piece in
    focus, a selected piece, a pair and a piece of Good company are dropped, and a room
    keeps the row this side has under its title, if any. A room's unknown category or
    collection is cleared.

    Args:
        present: The answer of get_highlights_bundle; None to read it here.
    """
    notes: list[str] = []
    sections = [
        bundle["categories"],
        bundle["heroes"],
        bundle["selected"],
        bundle["rooms"],
        bundle["company"],
        [] if bundle["spotlight"] is None else [bundle["spotlight"]],
    ]
    named = {row.get("sku") or row.get("lead_sku") for rows in sections for row in rows}
    named |= {row[side] for row in bundle["pairs"] for side in PAIR_SIDES}
    products = dict(
        ProductVariant.objects.filter(sku__in=named - {None}).values_list(
            "sku", "product_id"
        )
    )
    own = get_product_skus(product_ids=products.values())
    skus = {sku: own[product_id] for sku, product_id in products.items()}
    slugs = set(Category.objects.values_list("slug", flat=True))
    pages = {
        "category": slugs,
        "collection": set(Collection.objects.values_list("slug", flat=True)),
    }
    current = {
        row["title"]: row for row in (present or get_highlights_bundle())["rooms"]
    }

    def lacks(label: str, sku: str | None) -> bool:
        if sku is None or sku in skus:
            return False
        notes.append(f"{label}: piece {sku} is missing on the receiving side")
        return True

    categories = []
    for row in bundle["categories"]:
        label = f"category {row['slug']}"
        if row["slug"] not in slugs:
            notes.append(f"{label} is missing on the receiving side")
        else:
            lead = None if lacks(label, row["lead_sku"]) else row["lead_sku"]
            categories.append(row | {"lead_sku": skus.get(lead)})
    heroes = []
    for row in bundle["heroes"]:
        sku = None if lacks(f"hero {row['title']}", row["sku"]) else row["sku"]
        heroes.append(row | {"sku": skus.get(sku)})
    spotlight = bundle["spotlight"]
    if spotlight is not None:
        if lacks("piece in focus", spotlight["sku"]):
            spotlight = None
        else:
            spotlight = spotlight | {"sku": skus[spotlight["sku"]]}
    selected = [
        row | {"sku": skus[row["sku"]]}
        for row in bundle["selected"]
        if not lacks("selected piece", row["sku"])
    ]
    rooms = []
    for row in bundle["rooms"]:
        label = f"room {row['title']}"
        if lacks(label, row["sku"]):
            if row["title"] in current:
                rooms.append(current[row["title"]])
            continue
        for name, known in pages.items():
            if row[name] is not None and row[name] not in known:
                notes.append(
                    f"{label}: {name} {row[name]} is missing on the receiving side"
                )
                row = row | {name: None}
        rooms.append(row | {"sku": skus[row["sku"]]})
    pairs = [
        row | {side: skus[row[side]] for side in PAIR_SIDES}
        for row in bundle["pairs"]
        if not any(lacks(f"pair {row['question']}", row[side]) for side in PAIR_SIDES)
    ]
    company = [
        row | {"sku": skus[row["sku"]]}
        for row in bundle["company"]
        if not lacks("piece of Good company", row["sku"])
    ]
    return {
        "categories": categories,
        "heroes": heroes,
        "spotlight": spotlight,
        "selected": selected,
        "rooms": rooms,
        "pairs": pairs,
        "company": company,
    }, notes


def _write_highlights(rows: dict[str, Any]) -> None:
    """Write receivable highlight rows, bypassing imagekit's save signal.

    A hero is matched by its title, an active one first: it is updated and switched
    on, or created when there is none. The active heroes that are not listed are
    switched off, unless none is listed. Updates the active piece in focus, or
    creates one when there is none. Deletes the selected pieces and rooms that are
    not listed. The pairs and Good company are left to _write_pairs and
    _write_company.
    """
    now = timezone.now()
    products = dict(ProductVariant.objects.values_list("sku", "product_id"))
    categories = dict(Category.objects.values_list("slug", "pk"))
    collections = dict(Collection.objects.values_list("slug", "pk"))
    for row in rows["categories"]:
        fields = {
            name: value
            for name, value in row.items()
            if name not in ("slug", "lead_sku")
        }
        Category.objects.filter(slug=row["slug"]).update(
            **fields, lead_product_id=products.get(row["lead_sku"]), last_updated_at=now
        )
    titles: dict[str, int] = {}
    for title, pk in Hero.objects.order_by(
        "is_active", "-sortable_order", "-pk"
    ).values_list("title", "pk"):
        titles[title] = pk
    kept, new = [], []
    for row in rows["heroes"]:
        fields = {name: value for name, value in row.items() if name != "sku"}
        fields["product_id"] = products.get(row["sku"])
        if row["title"] in titles:
            kept.append(titles[row["title"]])
            Hero.objects.filter(pk=titles[row["title"]]).update(
                **fields, is_active=True, last_updated_at=now
            )
        else:
            new.append(Hero(**fields))
    if rows["heroes"]:
        Hero.objects.filter(is_active=True).exclude(pk__in=kept).update(
            is_active=False, last_updated_at=now
        )
    Hero.objects.bulk_create(new)
    spotlight = rows["spotlight"]
    if spotlight is not None:
        fields = {name: value for name, value in spotlight.items() if name != "sku"}
        fields["product_id"] = products.get(spotlight["sku"])
        active = Spotlight.objects.filter(is_active=True).first()
        if active is None:
            Spotlight.objects.bulk_create([Spotlight(**fields)])
        else:
            Spotlight.objects.filter(pk=active.pk).update(**fields, last_updated_at=now)
    pieces = dict(SelectedPiece.objects.values_list("product_id", "pk"))
    kept, new = [], []
    for row in rows["selected"]:
        fields = {name: value for name, value in row.items() if name != "sku"}
        product_id = products[row["sku"]]
        if product_id in pieces:
            kept.append(pieces[product_id])
            SelectedPiece.objects.filter(pk=pieces[product_id]).update(
                **fields, last_updated_at=now
            )
        else:
            new.append(SelectedPiece(product_id=product_id, **fields))
    SelectedPiece.objects.exclude(pk__in=kept).delete()
    SelectedPiece.objects.bulk_create(new)
    titles = {}
    for title, pk in Room.objects.order_by("-sortable_order", "-pk").values_list(
        "title", "pk"
    ):
        titles[title] = pk
    kept, new = [], []
    for row in rows["rooms"]:
        fields = {
            name: value
            for name, value in row.items()
            if name not in ("sku", "category", "collection")
        }
        fields["product_id"] = products[row["sku"]]
        fields["category_id"] = categories.get(row["category"])
        fields["collection_id"] = collections.get(row["collection"])
        if row["title"] in titles:
            kept.append(titles[row["title"]])
            Room.objects.filter(pk=titles[row["title"]]).update(
                **fields, last_updated_at=now
            )
        else:
            new.append(Room(**fields))
    Room.objects.exclude(pk__in=kept).delete()
    Room.objects.bulk_create(new)
    _write_pairs(rows["pairs"], products=products)
    _write_company(rows["company"], products=products)


def _write_pairs(rows: list[dict[str, Any]], *, products: dict[str, int]) -> None:
    """Make rows the active pairs, and queue the pictures of their pieces.

    A pair that asks the same of the same two pieces is updated and switched on, so it
    keeps its votes; an active one comes first. Any other active pair is switched off.
    """
    now = timezone.now()
    known = {
        (question, left, right): pk
        for question, left, right, pk in PiecePair.objects.order_by(
            "is_active", "pk"
        ).values_list("question", "left_id", "right_id", "pk")
    }
    kept, new = {}, []
    for row in rows:
        left, right = (products[row[side]] for side in PAIR_SIDES)
        pk = known.get((row["question"], left, right))
        if pk is not None:
            kept[pk] = {name: row[name] for name in PAIR_FIELDS}
            continue
        new.append(
            PiecePair(
                question=row["question"],
                left_id=left,
                right_id=right,
                **{name: row[name] for name in PAIR_FIELDS},
            )
        )
    PiecePair.objects.filter(is_active=True).exclude(pk__in=kept).update(
        is_active=False, last_updated_at=now
    )
    for pk, fields in kept.items():
        PiecePair.objects.filter(pk=pk).update(
            **fields, is_active=True, last_updated_at=now
        )
    PiecePair.objects.bulk_create(new)
    prepare_figures(
        product_ids=[products[row[side]] for row in rows for side in PAIR_SIDES]
    )


def _write_company(rows: list[dict[str, Any]], *, products: dict[str, int]) -> None:
    """Make rows the pieces of Good company, and queue their pictures."""
    pieces = {products[row["sku"]]: row for row in rows}
    CompanyPiece.objects.exclude(product__in=pieces).delete()
    for product_id, row in pieces.items():
        fields = {name: value for name, value in row.items() if name != "sku"}
        CompanyPiece.objects.update_or_create(product_id=product_id, defaults=fields)
    prepare_figures(product_ids=list(pieces))


def _check_highlights(bundle: Any) -> None:
    """Raise InvalidBundleError unless bundle has the shape of get_highlights_bundle."""
    if not isinstance(bundle, dict) or set(bundle) != set(HIGHLIGHT_SHAPES):
        raise InvalidBundleError(reason="it does not have the sections of highlights")
    for section, shape in HIGHLIGHT_SHAPES.items():
        key = HIGHLIGHT_KEYS.get(section)
        rows = bundle[section]
        if key is None:
            rows = [] if rows is None else [rows]
        model = HIGHLIGHT_MODELS.get(section)
        folder = _folder(model) if model else ""
        if not isinstance(rows, list) or not all(
            _is_row(row, shape=shape, folder=folder) for row in rows
        ):
            raise InvalidBundleError(reason=f"its {section} cannot be read")
        if key and len({row[key] for row in rows}) != len(rows):
            raise InvalidBundleError(reason=f"two of its {section} share a {key}")


def _is_row(row: Any, *, shape: dict[str, str], folder: str) -> bool:
    """Return whether row has exactly the fields of shape, each of its kind."""
    return (
        isinstance(row, dict)
        and set(row) == set(shape)
        and all(
            _is_value(row[name], kind=kind, folder=folder)
            for name, kind in shape.items()
        )
    )


def _is_value(value: Any, *, kind: str, folder: str) -> bool:
    """Return whether value is of a kind named in HIGHLIGHT_SHAPES.

    A kind ending in ? also takes its empty value: an empty name for a photo, None
    for anything else.
    """
    if kind.endswith("?") and (value is None or value == ""):
        return value == "" if kind == "photo?" else value is None
    match kind.rstrip("?"):
        case "key" | "slug":
            return _is_text(value, limit=TEXT_LIMIT) and bool(value)
        case "text":
            return _is_text(value, limit=TEXT_LIMIT)
        case "label":
            return _is_text(value, limit=LABEL_LIMIT) and bool(value)
        case "line":
            return _is_text(value, limit=LINE_LIMIT)
        case "long":
            return _is_text(value, limit=LONG_LIMIT)
        case "sku":
            return _is_text(value, limit=SKU_LIMIT) and bool(value)
        case "photo":
            return _is_photo_name(value, folder=folder)
        case "percent":
            return type(value) is int and 0 <= value <= 100
        case "order":
            return type(value) is int and value >= 0
    return False


def _check_bundle(bundle: Any) -> None:
    """Raise InvalidBundleError unless bundle has the shape of get_item_bundle."""
    if not isinstance(bundle, dict):
        raise InvalidBundleError(reason="it is not an object")
    if not _is_text(bundle.get("supplier"), limit=SKU_LIMIT) or not _is_text(
        bundle.get("sku"), limit=SKU_LIMIT
    ):
        raise InvalidBundleError(reason="it names no supplier and sku")
    if not _is_text(bundle.get("base", ""), limit=DIGEST_LIMIT):
        raise InvalidBundleError(reason="the digest it started from cannot be read")
    if bundle.get("status") == Status.REJECTED:
        return
    if bundle.get("status") != Status.ACCEPTED:
        raise InvalidBundleError(reason="its status is not accepted or rejected")
    product = bundle.get("product")
    if not isinstance(product, dict):
        raise InvalidBundleError(reason="an accepted item needs a product")
    category = product.get("category")
    if not (
        _is_text(product.get("name"), limit=TEXT_LIMIT)
        and product["name"]
        and _is_text(product.get("description"), limit=TEXT_LIMIT)
        and isinstance(product.get("long_description"), str)
        and _is_text(product.get("writer"), limit=WRITER_LIMIT)
        and (category is None or _is_text(category, limit=TEXT_LIMIT))
    ):
        raise InvalidBundleError(reason="the product's copy is missing or too long")
    values = product.get("values")
    if not isinstance(values, list) or not all(
        isinstance(row, list)
        and len(row) == 3
        and all(_is_text(part, limit=TEXT_LIMIT) and part for part in row)
        for row in values
    ):
        raise InvalidBundleError(reason="the attribute values cannot be read")
    images = product.get("images")
    if not isinstance(images, list) or not all(_is_photo(row) for row in images):
        raise InvalidBundleError(reason="the photos cannot be read")
    tags = product.get("tags", [])
    if not isinstance(tags, list) or not all(_is_tag(row) for row in tags):
        raise InvalidBundleError(reason="the tags cannot be read")


def _is_tag(row: Any) -> bool:
    """Return whether row is a valid tag entry of a bundle: kind, slug, name, source."""
    return (
        isinstance(row, list)
        and len(row) == 4
        and all(_is_text(part, limit=TAG_LIMIT) and part for part in row)
        and row[0] in Tag.Kind.values
        and TAG_SLUG.fullmatch(row[1]) is not None
        and row[3] in ProductTag.Source.values
    )


def _is_photo(row: Any) -> bool:
    return (
        isinstance(row, dict)
        and _is_photo_name(row.get("name"), folder=_folder(ProductImage))
        and type(row.get("sortable_order")) is int
        and row["sortable_order"] >= 0
        and _is_text(row.get("alt"), limit=TEXT_LIMIT)
        and isinstance(row.get("is_styled"), bool)
        and _is_text(row.get("source_url"), limit=URL_LIMIT)
        and _is_text(row.get("upscaler"), limit=WRITER_LIMIT)
    )


def _is_photo_name(value: Any, *, folder: str) -> bool:
    """Return whether value is the storage name of a photo in folder."""
    named = STORED_NAME.fullmatch(value) if isinstance(value, str) else None
    return named is not None and named["folder"] == folder


def _is_text(value: Any, *, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit
