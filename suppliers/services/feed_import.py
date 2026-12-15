import logging
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from decimal import Decimal
from itertools import batched
from pathlib import Path
from typing import Any, BinaryIO

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.utils import timezone

from catalog.models import ProductImage, ProductVariant
from common.money import quantize
from notifications.services import notify_feed_run
from suppliers.exceptions import TooManyDeactivationsError
from suppliers.feeds import get_feed_parser
from suppliers.feeds.base import FeedProduct
from suppliers.models import (
    StockMovement,
    Supplier,
    SupplierFeed,
    SupplierFeedRun,
    SupplierItem,
    SupplierStock,
)
from suppliers.services.pricing import is_price_held, reprice_variant, retail_price
from suppliers.services.review import build_movement, link_stocks, queue_images

logger = logging.getLogger(__name__)
Status = SupplierItem.Status
ITEM_FIELDS = (
    "name",
    "cost_price",
    "quantity",
    "weight_grams",
    "height_mm",
    "width_mm",
    "depth_mm",
    "pieces_per_carton",
    "image_urls",
)
BATCH_SIZE = 500
IMPORT_LOCK = 7_011
MAX_DEACTIVATED_PERCENT = 20
RUN_COUNTERS = (
    "created_count",
    "updated_count",
    "unchanged_count",
    "invalid_count",
    "skipped_count",
)


def import_feed(
    *,
    feed: SupplierFeed,
    source: BinaryIO,
    dry_run: bool = False,
    force: bool = False,
) -> SupplierFeedRun:
    """Import a feed: upsert its items, update their stocks, deactivate unseen ones.

    No product is made here; an item gets one when it is accepted. One import
    runs per supplier at a time: a second one waits until the first has ended.

    Args:
        feed: Feed to import; a new sku becomes an undecided item. A sku whose
            active item belongs to a feed of equal or better priority is skipped.
        source: Open binary file; its basename is stored as the run's source.
        dry_run: Roll everything back at the end, dropping queued image downloads.
            The whole file is one transaction then, so every stock row it
            writes stays locked until the end and a checkout that needs one
            waits; not for the live shop.
        force: Allow deactivating more than MAX_DEACTIVATED_PERCENT of the feed's
            active items.

    Returns:
        The finished SupplierFeedRun, its counters counting items; after a dry run
        the row no longer exists in the database.

    Raises:
        UnknownFeedParserError: when feed.parser is not configured.
        TooManyDeactivationsError: when force is off and the feed drops
            too many active items; what was imported stays, nothing deactivates.
        BusinessError: raised by the parser, e.g. UnknownStockStatusError.
        ImportError: when the configured parser class cannot be imported.
        xml.etree.ElementTree.ParseError: on malformed XML, raised mid-import.
    """
    with _supplier_import_lock(supplier_id=feed.supplier_id):
        if not dry_run:
            return _import_feed(feed=feed, source=source, force=force)
        with transaction.atomic():
            run = _import_feed(feed=feed, source=source, force=force)
            transaction.set_rollback(True)
    logger.info("Feed run %s was a dry run; everything is rolled back", run.pk)
    return run


@contextmanager
def _supplier_import_lock(*, supplier_id: int) -> Generator[None]:
    """Hold the supplier's import lock, waiting for an import that has it.

    Two imports of one supplier would each miss the items the other makes, so
    the second waits here and then reads what the first one wrote. The lock
    belongs to the database session and goes with it if the process dies.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s, %s)", [IMPORT_LOCK, supplier_id])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s, %s)", [IMPORT_LOCK, supplier_id]
            )


def _import_feed(
    *, feed: SupplierFeed, source: BinaryIO, force: bool
) -> SupplierFeedRun:
    """Create the run row and import; on any error or interrupt save it as FAILED."""
    run = SupplierFeedRun.objects.create(feed=feed, source=_source_name(source))
    logger.info("Feed run %s started: %s from %s", run.pk, feed.slug, run.source)
    try:
        rows = get_feed_parser(feed.parser).parse(source)
        item_ids, stock_ids = _import_rows(run=run, rows=rows)
        run.deactivated_count = _deactivate_missing(
            run=run, item_ids=item_ids, stock_ids=stock_ids, force=force
        )
    except BaseException as exc:
        run.status = SupplierFeedRun.Status.FAILED
        run.error = _error_text(exc)
        _finish_run(run=run)
        logger.warning("Feed run %s failed: %s", run.pk, run.error)
        raise
    run.status = SupplierFeedRun.Status.SUCCEEDED
    _finish_run(run=run)
    logger.info(
        "Feed run %s succeeded in %.1fs: %s created, %s updated, %s unchanged, "
        "%s deactivated, %s invalid, %s skipped, %s price warnings",
        run.pk,
        (run.finished_at - run.created_at).total_seconds(),
        run.created_count,
        run.updated_count,
        run.unchanged_count,
        run.deactivated_count,
        run.invalid_count,
        run.skipped_count,
        len(run.price_warnings),
    )
    return run


def _error_text(exc: BaseException) -> str:
    """Return a ValidationError's joined messages, else str(exc) or the class name."""
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    return str(exc) or type(exc).__name__


def _source_name(source: BinaryIO) -> str:
    """Return the basename of the source's name attribute, or "" when it has none."""
    return Path(getattr(source, "name", "")).name


def _finish_run(*, run: SupplierFeedRun) -> SupplierFeedRun:
    """Stamp finished_at, save the run and return it."""
    run.finished_at = timezone.now()
    run.save()
    notify_feed_run(run=run)
    return run


def _import_rows(
    *, run: SupplierFeedRun, rows: Iterable[FeedProduct]
) -> tuple[set[int], set[int]]:
    """Import rows in BATCH_SIZE batches, each committed in its own transaction.

    Returns:
        The pks of every item the rows created or updated, and of the stocks
        updated with them.
    """
    existing = _existing_item_ids(supplier=run.feed.supplier)
    item_ids, stock_ids = set(), set()
    for batch in batched(rows, BATCH_SIZE, strict=False):
        with _atomic_batch(run=run):
            items, stocks = _import_batch(run=run, batch=batch, existing=existing)
            item_ids.update(item.pk for item in items)
            stock_ids.update(stock.pk for stock in stocks)
    return item_ids, stock_ids


@contextmanager
def _atomic_batch(*, run: SupplierFeedRun) -> Generator[None]:
    """Open a transaction; on failure restore the run's counters and warnings."""
    counts = {name: getattr(run, name) for name in RUN_COUNTERS}
    warnings = len(run.price_warnings)
    try:
        with transaction.atomic():
            yield
    except BaseException:
        for name, count in counts.items():
            setattr(run, name, count)
        del run.price_warnings[warnings:]
        raise


def _existing_item_ids(*, supplier: Supplier) -> dict[str, int]:
    """Map sku to item pk across all of the supplier's feeds."""
    items = SupplierItem.objects.filter(supplier=supplier)
    return dict(items.values_list("sku", "pk"))


def _import_batch(
    *, run: SupplierFeedRun, batch: tuple[FeedProduct, ...], existing: dict[str, int]
) -> tuple[list[SupplierItem], list[SupplierStock]]:
    """Count invalid rows, update known skus and create the rest; last duplicate wins.

    Returns:
        The updated then created items, without skipped ones, and the stocks
        updated from the same rows; existing gains the newly created skus.
    """
    valid = [row for row in batch if _is_valid(row)]
    run.invalid_count += len(batch) - len(valid)
    rows = {row.sku: row for row in valid}
    updates = {existing[sku]: row for sku, row in rows.items() if sku in existing}
    creates = [row for sku, row in rows.items() if sku not in existing]
    items = _update_items(run=run, rows=updates) + _create_items(run=run, rows=creates)
    existing.update({item.sku: item.pk for item in items})
    _adopt_stocks(run=run, items=items)
    stocks = _update_stocks(
        run=run,
        rows={item.stock_id: rows[item.sku] for item in items if item.stock_id},
    )
    return items, stocks


def _is_valid(row: FeedProduct) -> bool:
    """Return whether the row has a sku and a positive cost price."""
    return bool(row.sku) and row.cost_price > 0


def _update_items(
    *, run: SupplierFeedRun, rows: dict[int, FeedProduct]
) -> list[SupplierItem]:
    """Lock and bulk-update items from rows, reactivating them under the run's feed.

    Returns:
        Every locked item the run's feed may claim, changed or not; items left to
        another feed are counted as skipped.
    """
    feed = run.feed
    locked = list(
        SupplierItem.objects.filter(pk__in=rows)
        .select_related("feed")
        .order_by("pk")
        .select_for_update(of=("self",))
    )
    items = [item for item in locked if not _is_outranked(row=item, feed=feed)]
    run.skipped_count += len(locked) - len(items)
    changed = [
        item for item in items if _update_item(item=item, row=rows[item.pk], feed=feed)
    ]
    SupplierItem.objects.bulk_update(
        changed, [*ITEM_FIELDS, "is_active", "feed", "last_updated_at"]
    )
    run.updated_count += len(changed)
    run.unchanged_count += len(items) - len(changed)
    return items


def _update_item(*, item: SupplierItem, row: FeedProduct, feed: SupplierFeed) -> bool:
    """Apply the row, the active flag and the feed in memory.

    Returns:
        Whether anything changed; last_updated_at is set by hand because bulk_update
        skips auto_now.
    """
    values = _item_values(row=row)
    if (
        item.is_active
        and item.feed_id == feed.pk
        and all(getattr(item, name) == value for name, value in values.items())
    ):
        return False
    for name, value in values.items():
        setattr(item, name, value)
    item.is_active = True
    item.feed = feed
    item.last_updated_at = timezone.now()
    return True


def _create_items(
    *, run: SupplierFeedRun, rows: list[FeedProduct]
) -> list[SupplierItem]:
    """Bulk-create an undecided item per row under the run's feed."""
    feed = run.feed
    items = SupplierItem.objects.bulk_create(
        [
            SupplierItem(
                supplier_id=feed.supplier_id,
                feed=feed,
                sku=row.sku,
                **_item_values(row=row),
            )
            for row in rows
        ]
    )
    run.created_count += len(items)
    return items


def _item_values(*, row: FeedProduct) -> dict[str, Any]:
    """Return the item fields a feed row sets, by field name."""
    return {
        "name": row.name,
        "cost_price": quantize(row.cost_price),
        "quantity": row.quantity,
        "weight_grams": row.weight_grams,
        "height_mm": row.height_mm,
        "width_mm": row.width_mm,
        "depth_mm": row.depth_mm,
        "pieces_per_carton": row.pieces_per_carton,
        "image_urls": list(row.image_urls),
    }


def _adopt_stocks(*, run: SupplierFeedRun, items: list[SupplierItem]) -> None:
    """Link items to the stock rows that carried their sku before them, and save.

    An item whose product was ever published counts as accepted, and one whose
    stock belongs to a feed that outranks the run's is left to that feed.
    """
    linked = link_stocks(items=items)
    now = timezone.now()
    for item in linked:
        stock = item.stock
        if item.status == Status.UNDECIDED and stock.variant.product.published_at:
            item.status = Status.ACCEPTED
        if _is_outranked(row=stock, feed=run.feed):
            item.feed = stock.feed
        item.last_updated_at = now
    SupplierItem.objects.bulk_update(
        linked, ["stock", "status", "feed", "last_updated_at"]
    )


def _update_stocks(
    *, run: SupplierFeedRun, rows: dict[int, FeedProduct]
) -> list[SupplierStock]:
    """Lock and bulk-update stocks from rows, reactivating them under the run's feed.

    Returns:
        Every locked stock the run's feed may claim, changed or not. Quantity never
        drops below quantity_allocated, feed_quantity and feed_price keep the feed's
        own figures and each quantity change writes an IMPORT movement; variants
        still at the last feed price are re-priced, prices not above cost add a run
        warning and image downloads are queued for products without images.
    """
    feed = run.feed
    locked = list(_lock_stocks(ids=list(rows)))
    stocks = [stock for stock in locked if not _is_outranked(row=stock, feed=feed)]
    changed, variants, movements = [], [], []
    for stock in stocks:
        row = rows[stock.pk]
        new_cost = quantize(row.cost_price)
        feed_price = retail_price(cost_price=new_cost, feed=feed)
        quantity = max(row.quantity, stock.quantity_allocated)
        if is_price_held(stock=stock, feed_price=feed_price, feed=feed):
            run.price_warnings.append(
                f"{stock.variant.sku}: price {stock.variant.price} held, "
                f"feed price jumped {stock.feed_price} -> {feed_price} "
                f"(cost {stock.cost_price} -> {new_cost})"
            )
            feed_price = stock.feed_price
        elif variant := reprice_variant(stock=stock, feed_price=feed_price):
            variants.append(variant)
        if stock.variant.price <= new_cost:
            run.price_warnings.append(
                f"{stock.variant.sku}: price {stock.variant.price} "
                f"is not above cost {new_cost}"
            )
        if quantity != stock.quantity:
            movements.append(
                build_movement(
                    stock=stock,
                    quantity_delta=quantity - stock.quantity,
                    reference=f"feed_run:{run.pk}",
                )
            )
        if not stock.has_images:
            queue_images(product_id=stock.variant.product_id, urls=row.image_urls)
        if _update_stock(
            stock=stock,
            row=row,
            cost_price=new_cost,
            quantity=quantity,
            feed_price=feed_price,
            feed=feed,
        ):
            changed.append(stock)
    SupplierStock.objects.bulk_update(
        changed,
        [
            "cost_price",
            "quantity",
            "feed_quantity",
            "feed_price",
            "pieces_per_carton",
            "is_active",
            "feed",
            "last_updated_at",
        ],
    )
    ProductVariant.objects.bulk_update(variants, ["price", "last_updated_at"])
    StockMovement.objects.bulk_create(movements)
    return stocks


def _lock_stocks(*, ids: Iterable[int]) -> QuerySet[SupplierStock]:
    """Build a locked queryset of the stocks annotated with has_images.

    Returns:
        An unevaluated select_for_update queryset in pk order with variant, product
        and feed joined; evaluate it inside a transaction.
    """
    has_images = Exists(
        ProductImage.objects.filter(product=OuterRef("variant__product_id"))
    )
    return (
        SupplierStock.objects.filter(pk__in=ids)
        .select_related("variant__product", "feed")
        .annotate(has_images=has_images)
        .order_by("pk")
        .select_for_update(of=("self",))
    )


def _is_outranked(*, row: SupplierItem | SupplierStock, feed: SupplierFeed) -> bool:
    """Return whether another feed of equal or better priority owns the active row."""
    owner = row.feed
    return (
        owner is not None
        and owner.pk != feed.pk
        and row.is_active
        and owner.priority <= feed.priority
    )


def _update_stock(
    *,
    stock: SupplierStock,
    row: FeedProduct,
    cost_price: Decimal,
    quantity: int,
    feed_price: Decimal,
    feed: SupplierFeed,
) -> bool:
    """Apply cost, quantities, feed price, carton size, active flag and feed in memory.

    Returns:
        Whether anything changed; last_updated_at is set by hand because bulk_update
        skips auto_now.
    """
    current = (
        stock.cost_price,
        stock.quantity,
        stock.feed_quantity,
        stock.feed_price,
        stock.pieces_per_carton,
        stock.is_active,
        stock.feed_id,
    )
    new = (
        cost_price,
        quantity,
        row.quantity,
        feed_price,
        row.pieces_per_carton,
        True,
        feed.pk,
    )
    if current == new:
        return False
    stock.cost_price = cost_price
    stock.quantity = quantity
    stock.feed_quantity = row.quantity
    stock.feed_price = feed_price
    stock.pieces_per_carton = row.pieces_per_carton
    stock.is_active = True
    stock.feed = feed
    stock.last_updated_at = timezone.now()
    return True


def _deactivate_missing(
    *, run: SupplierFeedRun, item_ids: set[int], stock_ids: set[int], force: bool
) -> int:
    """Deactivate the feed's active items and stocks the run did not see.

    A stock made after the run started is left alone.

    Returns:
        The number of items deactivated.

    Raises:
        TooManyDeactivationsError: when force is off and more than
            MAX_DEACTIVATED_PERCENT of the active items are absent; nothing is
            deactivated then.
    """
    feed = run.feed
    active = SupplierItem.objects.filter(feed=feed, is_active=True)
    missing = active.exclude(pk__in=item_ids)
    total, count = active.count(), missing.count()
    if not force and count * 100 > total * MAX_DEACTIVATED_PERCENT:
        raise TooManyDeactivationsError(count=count, total=total)
    now = timezone.now()
    SupplierStock.objects.filter(
        feed=feed, is_active=True, created_at__lt=run.created_at
    ).exclude(pk__in=stock_ids).update(is_active=False, last_updated_at=now)
    return missing.update(is_active=False, last_updated_at=now)
