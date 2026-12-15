import logging
import re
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
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductImage,
    ProductTypeAttribute,
)
from catalog.services import (
    ProductCopy,
    replace_product_copy,
    set_product_attribute_values,
)
from catalog.tasks import generate_product_image_renditions_task
from common.tasks import enqueue_on_commit
from suppliers.models import (
    SupplierFeed,
    SupplierItem,
    SupplierStock,
)
from suppliers.selectors import is_feed_import_running
from suppliers.services import review_items
from suppliers.tasks import import_supplier_feed_task
from transfer.exceptions import (
    FeedImportRunningError,
    InvalidBundleError,
    InvalidPhotoError,
    MissingPhotosError,
    UnknownItemError,
)
from transfer.remote import RemoteError, send_item, send_photo
from transfer.selectors import (
    ChangedItem,
    get_bundle_digest,
    get_bundle_items,
    get_item_bundle,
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
PHOTO_NAME = re.compile(
    re.escape(f"{ProductImage._meta.app_label}/{ProductImage._meta.model_name}/")
    + r"[0-9a-f]{32}\.(jpg|jpeg|png|webp)"
)
PHOTO_FIELDS = ("sortable_order", "alt", "is_styled", "source_url", "upscaler")
FEED_MAX_BYTES = 50 * 1024 * 1024
BATCH_SIZE = 500
TEXT_LIMIT = 255
WRITER_LIMIT = 50
URL_LIMIT = 500
SKU_LIMIT = 64
DIGEST_LIMIT = 64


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
    unpublished product if needed, then writes the bundle's copy and photos. An item
    changed locally since the sender's base is kept unless force is set. Publishes
    nothing and deletes no product or file; photos absent from the bundle are removed
    from the product. The item is row-locked throughout.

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
        IntegrityError: when another product has the slug derived from the new name.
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
    """Store a pushed product photo unmodified under its given name.

    Written to a temporary file and renamed, so a partial file never has the final
    name.

    Args:
        name: Storage name of the photo, as generated by image_upload_to.
        content: The whole file.

    Returns:
        Whether the file was written; False when the name already exists.

    Raises:
        InvalidPhotoError: when the name is not that of a product photo, or the
            content is unreadable, does not match the extension or has a side over
            PHOTO_MAX_EDGE pixels.
    """
    if not PHOTO_NAME.fullmatch(name):
        raise InvalidPhotoError(reason="its name is not a product photo's")
    if default_storage.exists(name):
        return False
    try:
        with Image.open(BytesIO(content)) as photo:
            if photo.format != PHOTO_FORMATS[Path(name).suffix]:
                raise InvalidPhotoError(reason="it is not the image its name says")
            if max(photo.size) > PHOTO_MAX_EDGE:
                raise InvalidPhotoError(
                    reason=f"it is larger than {PHOTO_MAX_EDGE} pixels"
                )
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
        if exc.code != "missing_photos":
            raise
        asked = set(exc.data.get("missing", []))
    product = bundle["product"] or {}
    for row in product.get("images", []):
        if row["name"] in asked:
            with default_storage.open(row["name"], "rb") as file:
                send_photo(name=row["name"], content=file.read())
    return send_item(bundle=bundle, base=base, force=force)


def queue_feed_import(
    *, feed: SupplierFeed, content: bytes, force: bool = False
) -> None:
    """Store a pushed feed file outside media and queue its import.

    Args:
        feed: Feed the file belongs to.
        content: The whole feed file.
        force: Passed to import_feed.

    Raises:
        FeedImportRunningError: when an import of the feed is in progress.
    """
    if is_feed_import_running(feed=feed):
        raise FeedImportRunningError(feed=feed)
    root = Path(settings.TRANSFER_FEED_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{timezone.now():%Y%m%dT%H%M%S}-{feed.slug}-{token_hex(4)}.xml"
    path.write_bytes(content)
    import_supplier_feed_task.enqueue(feed_id=feed.pk, path=str(path), force=force)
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
    """Return the outcome of a bundle that was not applied, with the reason."""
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
    """Accept the item and write the bundle's photos and copy to its product.

    Raises:
        MissingPhotosError: before anything is written.
    """
    missing = [
        row["name"] for row in data["images"] if not default_storage.exists(row["name"])
    ]
    if missing:
        raise MissingPhotosError(names=missing)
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
    if product.name != data["name"]:
        notes.append("its name was kept, because the product was published")
    return AppliedBundle(result=APPLIED, complete=complete, notes=notes)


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

    Rows whose attribute is not a product attribute of the product type are skipped and
    noted.
    """
    attributes = {
        attribute.slug: attribute
        for attribute in Attribute.objects.filter(
            producttypeattribute__product_type_id=product.product_type_id,
            producttypeattribute__scope=ProductTypeAttribute.Scope.PRODUCT,
        )
    }
    values = []
    for attribute_slug, value_slug, name in rows:
        attribute = attributes.get(attribute_slug)
        if attribute is None:
            note = f"attribute {attribute_slug} is missing on the receiving side"
            if note not in notes:
                notes.append(note)
            continue
        value, _ = AttributeValue.objects.get_or_create(
            attribute=attribute, slug=value_slug, defaults={"name": name}
        )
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


def _is_photo(row: Any) -> bool:
    """Return whether row is a valid photo entry of a bundle."""
    return (
        isinstance(row, dict)
        and isinstance(row.get("name"), str)
        and PHOTO_NAME.fullmatch(row["name"]) is not None
        and type(row.get("sortable_order")) is int
        and row["sortable_order"] >= 0
        and _is_text(row.get("alt"), limit=TEXT_LIMIT)
        and isinstance(row.get("is_styled"), bool)
        and _is_text(row.get("source_url"), limit=URL_LIMIT)
        and _is_text(row.get("upscaler"), limit=WRITER_LIMIT)
    )


def _is_text(value: Any, *, limit: int) -> bool:
    """Return whether value is a string of at most limit characters."""
    return isinstance(value, str) and len(value) <= limit
