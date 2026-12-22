import logging
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from functools import partial
from itertools import batched
from pathlib import Path
from typing import Any, BinaryIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.utils import timezone

from catalog.models import ProductImage, ProductVariant
from common.locks import session_lock
from common.money import quantize
from notifications.services import notify_feed_run
from suppliers.exceptions import TooManyDeactivationsError
from suppliers.feeds import get_feed_parser
from suppliers.feeds.base import FeedProduct
from suppliers.models import (
    ITEM_NAME_LENGTH,
    ITEM_SKU_LENGTH,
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
STOCK_FIELDS = (
    "cost_price",
    "quantity",
    "feed_quantity",
    "feed_price",
    "pieces_per_carton",
)
CLAIM_FIELDS = ("is_active", "feed", "last_updated_at")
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

    Creates no products. Imports of one supplier are serialized by an advisory lock.

    Args:
        feed: Feed to import; a new sku becomes an undecided item. A sku whose
            active item belongs to another feed of equal or better priority is
            skipped.
        source: Open binary file; its basename is stored as the run's source.
        dry_run: Roll everything back at the end, including queued image downloads.
            Runs in a single transaction that locks every written stock row until
            the end and blocks checkouts needing them; do not use in production.
        force: Allow deactivating more than MAX_DEACTIVATED_PERCENT of the feed's
            active items.

    Returns:
        The finished run, its counters counting items. After a dry run the row does
        not exist in the database.

    Raises:
        UnknownFeedParserError: when feed.parser is not configured.
        TooManyDeactivationsError: when force is off and too many active items are
            absent from the feed; imported rows are kept and nothing is deactivated.
        BusinessError: raised by the parser mid-import, e.g. UnreadableFeedError or
            UnknownStockStatusError; the batches before it are kept.
        ImportError: when the configured parser class cannot be imported.
    """
    with session_lock(namespace=IMPORT_LOCK, key=str(feed.supplier_id)):
        if not dry_run:
            return _import_feed(feed=feed, source=source, force=force)
        with transaction.atomic():
            run = _import_feed(feed=feed, source=source, force=force)
            transaction.set_rollback(True)
    logger.info("Feed run %s was a dry run; everything is rolled back", run.pk)
    return run


def _import_feed(
    *, feed: SupplierFeed, source: BinaryIO, force: bool
) -> SupplierFeedRun:
    """Create the run row and import; mark the run FAILED on any error or interrupt."""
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
    if isinstance(exc, ValidationError):
        return " ".join(exc.messages)
    return str(exc) or type(exc).__name__


def _source_name(source: BinaryIO) -> str:
    """Return the basename of the source's name attribute, or "" when it has none."""
    return Path(getattr(source, "name", "")).name


def _finish_run(*, run: SupplierFeedRun) -> SupplierFeedRun:
    run.finished_at = timezone.now()
    run.save()
    notify_feed_run(run=run)
    return run


def _import_rows(
    *, run: SupplierFeedRun, rows: Iterable[FeedProduct]
) -> tuple[set[int], set[int]]:
    """Import rows in batches of BATCH_SIZE, one transaction per batch.

    Returns:
        The pks of the items and of the stocks the run's feed claimed, including
        unchanged ones.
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
    """Update known skus, create new ones and update their stocks.

    Invalid rows are counted and dropped; the last row of a duplicate sku wins.
    Adds the created skus to existing.

    Returns:
        The claimed and created items, without skipped ones, and their stocks.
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
    return 0 < len(row.sku) <= ITEM_SKU_LENGTH and row.cost_price > 0


def _update_items(
    *, run: SupplierFeedRun, rows: dict[int, FeedProduct]
) -> list[SupplierItem]:
    """Lock and bulk-update items from rows, reactivating them under the run's feed.

    Returns:
        Every item the run's feed may claim, changed or not; items of an outranking
        feed are counted as skipped.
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
        item
        for item in items
        if _claim(row=item, feed=feed, values=_item_values(row=rows[item.pk]))
    ]
    SupplierItem.objects.bulk_update(changed, [*ITEM_FIELDS, *CLAIM_FIELDS])
    run.updated_count += len(changed)
    run.unchanged_count += len(items) - len(changed)
    return items


def _claim(
    *, row: SupplierItem | SupplierStock, feed: SupplierFeed, values: dict[str, Any]
) -> bool:
    """Set values on the row in memory, and make it an active row of the feed.

    Sets last_updated_at explicitly because bulk_update skips auto_now.

    Returns:
        Whether anything changed.
    """
    if (
        row.is_active
        and row.feed_id == feed.pk
        and all(getattr(row, name) == value for name, value in values.items())
    ):
        return False
    for name, value in values.items():
        setattr(row, name, value)
    row.is_active = True
    row.feed = feed
    row.last_updated_at = timezone.now()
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
    return {
        "name": row.name[:ITEM_NAME_LENGTH],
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
    """Link items to existing stock rows with their sku and save them.

    An undecided item whose product was ever published becomes accepted. An item
    whose stock belongs to an outranking feed is assigned to that feed.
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

    Quantity never drops below quantity_allocated; feed_quantity keeps the feed's own
    figure. Each quantity change writes an IMPORT movement. Variants still at the last
    feed price are re-priced, which is logged, unless the price is held, in which case
    feed_price is kept. Held prices and prices not above cost add a run warning. Image
    downloads are queued for products without images.

    Returns:
        Every stock the run's feed may claim, changed or not.
    """
    feed = run.feed
    locked = list(_lock_stocks(ids=list(rows)))
    stocks = [stock for stock in locked if not _is_outranked(row=stock, feed=feed)]
    changed, variants, movements, repriced = [], [], [], []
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
            repriced.append(f"{variant.pk}: {stock.feed_price} -> {feed_price}")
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
        values = {
            "cost_price": new_cost,
            "quantity": quantity,
            "feed_quantity": row.quantity,
            "feed_price": feed_price,
            "pieces_per_carton": row.pieces_per_carton,
        }
        if _claim(row=stock, feed=feed, values=values):
            changed.append(stock)
    SupplierStock.objects.bulk_update(changed, [*STOCK_FIELDS, *CLAIM_FIELDS])
    ProductVariant.objects.bulk_update(variants, ["price", "last_updated_at"])
    StockMovement.objects.bulk_create(movements)
    if repriced:
        transaction.on_commit(
            partial(
                logger.info,
                "Feed run %s re-priced %s variant(s): %s",
                run.pk,
                len(repriced),
                ", ".join(repriced),
            )
        )
    return stocks


def _lock_stocks(*, ids: Iterable[int]) -> QuerySet[SupplierStock]:
    """Return an unevaluated select_for_update queryset of stocks, in pk order.

    Annotates has_images and joins variant, product and feed. Evaluate it inside a
    transaction.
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


def _deactivate_missing(
    *, run: SupplierFeedRun, item_ids: set[int], stock_ids: set[int], force: bool
) -> int:
    """Deactivate the feed's active items and stocks absent from the run.

    Stocks created after the run started are skipped.

    Returns:
        The number of items deactivated.

    Raises:
        TooManyDeactivationsError: when force is off and more than
            MAX_DEACTIVATED_PERCENT of the active items are absent; nothing is
            deactivated.
    """
    feed = run.feed
    active = SupplierItem.objects.filter(feed=feed, is_active=True)
    missing = active.exclude(pk__in=item_ids)
    missing_ids = list(missing.values_list("pk", flat=True))
    total, count = active.count(), len(missing_ids)
    if not force and count * 100 > total * MAX_DEACTIVATED_PERCENT:
        raise TooManyDeactivationsError(count=count, total=total)
    now = timezone.now()
    SupplierStock.objects.filter(
        feed=feed, is_active=True, created_at__lt=run.created_at
    ).exclude(pk__in=stock_ids).update(is_active=False, last_updated_at=now)
    missing.update(is_active=False, last_updated_at=now)
    if missing_ids:
        logger.info(
            "Feed run %s deactivated supplier item(s) %s",
            run.pk,
            ", ".join(map(str, missing_ids)),
        )
    return count
