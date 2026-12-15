import logging
from collections import defaultdict
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from itertools import batched
from pathlib import Path
from typing import Any, BinaryIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Exists, Max, OuterRef, ProtectedError, QuerySet
from django.utils import timezone

from accounts.models import User
from catalog.models import Product, ProductImage, ProductVariant
from catalog.services import get_free_product_slugs
from catalog.tasks import download_product_image_task
from common.money import quantize
from common.tasks import enqueue_on_commit
from newsletter.models import StockAlert
from newsletter.services import send_stock_alert
from notifications.services import notify_feed_run, notify_feed_stale
from suppliers.exceptions import (
    InsufficientStockError,
    ItemConflictError,
    ItemHasNoFeedError,
    ItemHasProductError,
    ItemProductInUseError,
    TooManyDeactivationsError,
)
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
from suppliers.selectors import get_available_quantities

logger = logging.getLogger(__name__)

Reason = StockMovement.Reason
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
MAX_PRICE_JUMP_PERCENT = 50
PARCEL_MAX_WEIGHT_GRAMS = 30_000
RUN_COUNTERS = (
    "created_count",
    "updated_count",
    "unchanged_count",
    "invalid_count",
    "skipped_count",
)


def adjust_stock(
    *,
    stock: SupplierStock,
    quantity_delta: int = 0,
    allocated_delta: int = 0,
    reason: str,
    reference: str = "",
    user: User | None = None,
) -> SupplierStock:
    """Apply quantity/allocation deltas to a locked stock row and record the movement.

    Args:
        stock: Row to change; re-fetched and row-locked inside the call.
        quantity_delta: Change to the on-hand quantity.
        allocated_delta: Change to the reserved quantity.
        reason: StockMovement.Reason value stored on the movement.
        reference: Movement reference, e.g. "order:42".
        user: Stored as the movement's created_by.

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        InsufficientStockError: when quantity or allocated would go
            negative or allocated would exceed quantity.
    """
    with transaction.atomic():
        locked = SupplierStock.objects.select_for_update().get(pk=stock.pk)
        quantity = locked.quantity + quantity_delta
        allocated = locked.quantity_allocated + allocated_delta
        if quantity < 0 or allocated < 0 or allocated > quantity:
            raise InsufficientStockError(stock=locked)
        locked.quantity = quantity
        locked.quantity_allocated = allocated
        locked.save(update_fields=["quantity", "quantity_allocated", "last_updated_at"])
        StockMovement.objects.create(
            stock=locked,
            quantity_delta=quantity_delta,
            allocated_delta=allocated_delta,
            reason=reason,
            reference=reference,
            created_by=user,
        )
    return locked


def set_stock_quantity(
    *,
    stock: SupplierStock,
    quantity: int,
    reason: str = Reason.MANUAL,
    reference: str = "",
    user: User | None = None,
) -> SupplierStock:
    """Set a stock row's on-hand quantity to an absolute value via adjust_stock.

    Args:
        stock: Row to change; re-fetched and row-locked inside the call.
        quantity: New on-hand quantity.
        reason: Movement reason, MANUAL by default.
        reference: Movement reference.
        user: Stored as the movement's created_by.

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        InsufficientStockError: when quantity is negative or below the
            allocated quantity.
    """
    with transaction.atomic():
        locked = SupplierStock.objects.select_for_update().get(pk=stock.pk)
        return adjust_stock(
            stock=locked,
            quantity_delta=quantity - locked.quantity,
            reason=reason,
            reference=reference,
            user=user,
        )


def allocate_stock(
    *, stock: SupplierStock, quantity: int, reference: str = ""
) -> SupplierStock:
    """Reserve units of a stock row for an order.

    Args:
        stock: Row to reserve against; re-fetched and row-locked.
        quantity: Units to reserve.
        reference: Movement reference, e.g. "order:42".

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        InsufficientStockError: if allocated would exceed quantity.
    """
    return adjust_stock(
        stock=stock,
        allocated_delta=quantity,
        reason=Reason.ALLOCATE,
        reference=reference,
    )


def deallocate_stock(
    *, stock: SupplierStock, quantity: int, reference: str = ""
) -> SupplierStock:
    """Release reserved units of a stock row, keeping on-hand within the feed's count.

    Units the import kept only to cover the reservation go with it; on-hand quantity of
    a stock without a feed_quantity never changes.

    Args:
        stock: Row to release on; re-fetched and row-locked.
        quantity: Units to release.
        reference: Movement reference, e.g. "order:42".

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        InsufficientStockError: when quantity exceeds the allocated units.
    """
    with transaction.atomic():
        locked = SupplierStock.objects.select_for_update().get(pk=stock.pk)
        return adjust_stock(
            stock=locked,
            quantity_delta=-_unbacked_units(stock=locked, released=quantity),
            allocated_delta=-quantity,
            reason=Reason.DEALLOCATE,
            reference=reference,
        )


def _unbacked_units(*, stock: SupplierStock, released: int) -> int:
    """Return on-hand units left above the feed once released units are unallocated."""
    if stock.feed_quantity is None:
        return 0
    backed = max(stock.feed_quantity, stock.quantity_allocated - released)
    return max(stock.quantity - backed, 0)


def fulfill_stock(
    *, stock: SupplierStock, quantity: int, reference: str = ""
) -> SupplierStock:
    """Consume reserved units on shipment, lowering both quantity and allocation.

    Args:
        stock: Row to consume from; re-fetched and row-locked.
        quantity: Units shipped.
        reference: Movement reference, e.g. "fulfillment:7".

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        InsufficientStockError: when quantity exceeds the allocated units.
    """
    return adjust_stock(
        stock=stock,
        quantity_delta=-quantity,
        allocated_delta=-quantity,
        reason=Reason.FULFILL,
        reference=reference,
    )


def remind_stale_feeds() -> int:
    """Tell the Discord channel about each feed that is due for an import.

    A feed is due when it has stock for sale and its last successful import
    ended more than SUPPLIER_FEED_STALE_DAYS ago, or it never had one. Call it
    once a day: a feed is named again each day until it is imported.

    Returns:
        The number of feeds named.
    """
    limit = timezone.now() - timedelta(days=settings.SUPPLIER_FEED_STALE_DAYS)
    for_sale = SupplierStock.objects.filter(feed=OuterRef("pk"), is_active=True)
    reminded = 0
    for feed in SupplierFeed.objects.filter(Exists(for_sale)).order_by("pk"):
        imported_at = SupplierFeedRun.objects.filter(
            feed=feed, status=SupplierFeedRun.Status.SUCCEEDED
        ).aggregate(last=Max("finished_at"))["last"]
        if imported_at is None or imported_at < limit:
            notify_feed_stale(feed=feed, imported_at=imported_at)
            reminded += 1
    if reminded:
        logger.info("Reminded of %s feed(s) due for an import", reminded)
    return reminded


def send_due_stock_alerts() -> int:
    """Email everyone waiting for a variant that can be bought again.

    Each confirmed alert whose variant is published and has units for sale gets
    one email and is deleted, whatever brought the units back: a feed import, a
    change in the admin or a canceled order.

    Returns:
        The number of alerts sent.
    """
    alerts = list(
        StockAlert.objects.filter(
            confirmed_at__isnull=False, variant__product__is_published=True
        ).select_related("variant__product__product_type")
    )
    if not alerts:
        return 0
    available = get_available_quantities(
        variants={alert.variant_id: alert.variant for alert in alerts}.values()
    )
    sent = 0
    for alert in alerts:
        units = available.get(alert.variant_id)
        if (units is None or units > 0) and send_stock_alert(alert=alert):
            sent += 1
    return sent


def retail_price(*, cost_price: Decimal, feed: SupplierFeed) -> Decimal:
    """Return the shop price a feed gives a cost price.

    Args:
        cost_price: What the supplier charges.
        feed: Feed whose price_multiplier applies.

    Returns:
        cost_price times the multiplier, quantized to 2 places.
    """
    return quantize(cost_price * feed.price_multiplier)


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


def review_items(
    *, items: Iterable[SupplierItem], status: str, download_photos: bool = True
) -> list[SupplierItem]:
    """Record the decision on supplier items and act on it.

    Accepting gives each item without a stock an unpublished product, a default
    variant and a stock, or links the stock row that already carries its sku.
    Rejecting an item that has a product deletes the product, which is only
    allowed while it is as the import made it; its photo files stay in storage.

    Args:
        items: Items to decide; read again and row-locked inside the call.
        status: SupplierItem.Status value to give them.
        download_photos: Queue the download of the feed's photos for the products
            made.

    Returns:
        The locked, re-fetched items, not the passed instances.

    Raises:
        ItemHasNoFeedError: when an accepted item has no feed and no stock.
        ItemHasProductError: when an item with a product goes back to undecided.
        ItemProductInUseError: when a rejected item's product was published,
            written or given another variant, or something still refers to it.
        ItemConflictError: when an accepted item's SKU already belongs to
            another variant or stock row.
    """
    items = list(items)
    try:
        with transaction.atomic():
            locked = list(
                SupplierItem.objects.filter(pk__in=[item.pk for item in items])
                .select_related("feed", "stock__variant__product")
                .order_by("pk")
                .select_for_update(of=("self",))
            )
            for item in locked:
                check_item_status(item=item, status=status)
            if status == Status.ACCEPTED:
                _link_stocks(items=locked)
                _create_products(
                    items=[item for item in locked if item.stock_id is None],
                    download_photos=download_photos,
                )
            elif status == Status.REJECTED:
                for item in locked:
                    if item.stock_id is not None:
                        _delete_product(item=item)
            now = timezone.now()
            for item in locked:
                item.status = status
                item.last_updated_at = now
            SupplierItem.objects.bulk_update(
                locked, ["status", "stock", "last_updated_at"]
            )
    except IntegrityError as exc:
        named = items[0] if len(items) == 1 else "One of the items"
        raise ItemConflictError(item=named) from exc
    logger.info("Supplier items marked %s: %s", status, len(locked))
    return locked


def undo_item_decision(*, item: SupplierItem) -> SupplierItem:
    """Put a decided item back to undecided.

    An accepted item is rejected on the way, which deletes the product that
    accepting made, under the rules of rejecting.

    Args:
        item: Item to undo; re-fetched and row-locked inside the call.

    Returns:
        The locked, re-fetched item, undecided.

    Raises:
        ItemProductInUseError: when the accepted item's product was published,
            written or given another variant, or something still refers to it.
    """
    with transaction.atomic():
        if item.status == Status.ACCEPTED:
            review_items(items=[item], status=Status.REJECTED)
        [undone] = review_items(items=[item], status=Status.UNDECIDED)
    return undone


def check_item_status(*, item: SupplierItem, status: str) -> None:
    """Check that an item may be given status.

    Args:
        item: Item to decide, with its feed and stock as they are now.
        status: SupplierItem.Status value it would get.

    Raises:
        ItemHasNoFeedError: when an accepted item has no feed and no stock.
        ItemHasProductError: when an item with a product goes back to undecided.
        ItemProductInUseError: when a rejected item's product was published,
            written or given another variant.
    """
    stock = item.stock
    if stock is None:
        if status == Status.ACCEPTED and item.feed is None:
            raise ItemHasNoFeedError(item=item)
        return
    if status == Status.ACCEPTED:
        return
    if status == Status.UNDECIDED:
        if item.status != Status.UNDECIDED:
            raise ItemHasProductError(item=item)
        return
    product = stock.variant.product
    siblings = ProductVariant.objects.filter(product=product).exclude(
        pk=stock.variant_id
    )
    if (
        product.published_at
        or product.description
        or product.writer
        or siblings.exists()
    ):
        raise ItemProductInUseError(item=item)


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
    linked = _link_stocks(items=items)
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


def _link_stocks(*, items: list[SupplierItem]) -> list[SupplierItem]:
    """Point stock-less items at the unlinked stock rows that carry their sku.

    Returns:
        The items that got a stock, changed in memory only; each stock comes with
        its feed, variant and product.
    """
    unlinked = {
        (item.supplier_id, item.sku): item for item in items if item.stock_id is None
    }
    if not unlinked:
        return []
    stocks = SupplierStock.objects.filter(
        supplier_id__in={supplier_id for supplier_id, _ in unlinked},
        supplier_sku__in={sku for _, sku in unlinked},
        item=None,
    ).select_related("feed", "variant__product")
    linked = []
    for stock in stocks:
        item = unlinked.get((stock.supplier_id, stock.supplier_sku))
        if item is not None:
            item.stock = stock
            linked.append(item)
    return linked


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
        if _is_price_held(stock=stock, feed_price=feed_price, feed=feed):
            run.price_warnings.append(
                f"{stock.variant.sku}: price {stock.variant.price} held, "
                f"feed price jumped {stock.feed_price} -> {feed_price} "
                f"(cost {stock.cost_price} -> {new_cost})"
            )
            feed_price = stock.feed_price
        elif variant := _repriced_variant(stock=stock, feed_price=feed_price):
            variants.append(variant)
        if stock.variant.price <= new_cost:
            run.price_warnings.append(
                f"{stock.variant.sku}: price {stock.variant.price} "
                f"is not above cost {new_cost}"
            )
        if quantity != stock.quantity:
            movements.append(
                _movement(
                    stock=stock,
                    quantity_delta=quantity - stock.quantity,
                    reference=f"feed_run:{run.pk}",
                )
            )
        if not stock.has_images:
            _queue_images(product_id=stock.variant.product_id, urls=row.image_urls)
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


def _follows_feed(*, stock: SupplierStock) -> bool:
    """Tell whether the stock's variant still has the last feed price and no sale."""
    variant = stock.variant
    return variant.compare_at_price is None and variant.price == stock.feed_price


def _is_price_held(
    *, stock: SupplierStock, feed_price: Decimal, feed: SupplierFeed
) -> bool:
    """Tell whether a feed price that moved too far is kept off the variant.

    A variant that follows the feed is held when the new feed price is more than
    MAX_PRICE_JUMP_PERCENT away from the last one the same feed gave. The stock
    keeps that last feed price while held, so every import warns again and the
    variant still follows the feed: a feed that comes back re-prices it, and
    editing the price by hand ends the hold.
    """
    old = stock.feed_price
    return (
        _follows_feed(stock=stock)
        and stock.feed_id == feed.pk
        and old is not None
        and old > 0
        and abs(feed_price - old) * 100 > old * MAX_PRICE_JUMP_PERCENT
    )


def _repriced_variant(
    *, stock: SupplierStock, feed_price: Decimal
) -> ProductVariant | None:
    """Re-price the stock's variant in memory while it still has the last feed price.

    Returns:
        The variant with price and last_updated_at set, or None when the price was
        edited, already equals feed_price or compare_at_price is set.
    """
    variant = stock.variant
    if not _follows_feed(stock=stock) or variant.price == feed_price:
        return None
    variant.price = feed_price
    variant.last_updated_at = timezone.now()
    return variant


def _create_products(*, items: list[SupplierItem], download_photos: bool) -> None:
    """Give each item a product, a default variant and a stock, linked in memory.

    An IMPORT movement is written for each non-zero quantity, and the stock is
    active only while the item is.

    Raises:
        ItemConflictError: when the item's variant already has a stock of the
            supplier.
    """
    by_feed = defaultdict(list)
    for item in items:
        by_feed[item.feed].append(item)
    for feed, group in by_feed.items():
        rows = [_row(item=item) for item in group]
        variants = _variants_for_rows(rows=rows, feed=feed)
        taken = set(
            SupplierStock.objects.filter(
                supplier_id=feed.supplier_id, variant__in=variants
            ).values_list("variant_id", flat=True)
        )
        for item, variant in zip(group, variants, strict=True):
            if variant.pk in taken:
                raise ItemConflictError(item=item)
        stocks = SupplierStock.objects.bulk_create(
            [
                _stock(variant=variant, row=row, feed=feed, is_active=item.is_active)
                for item, variant, row in zip(group, variants, rows, strict=True)
            ]
        )
        StockMovement.objects.bulk_create(
            [
                _movement(
                    stock=stock,
                    quantity_delta=stock.quantity,
                    reference=f"supplier_item:{item.pk}",
                )
                for item, stock in zip(group, stocks, strict=True)
                if stock.quantity
            ]
        )
        for item, stock, row in zip(group, stocks, rows, strict=True):
            item.stock = stock
            if download_photos:
                _queue_images(product_id=stock.variant.product_id, urls=row.image_urls)


def _delete_product(*, item: SupplierItem) -> None:
    """Delete the product behind the item's stock and unlink the item in memory.

    Raises:
        ItemProductInUseError: when a protected row still refers to the product.
    """
    try:
        item.stock.variant.product.delete()
    except ProtectedError as exc:
        raise ItemProductInUseError(item=item) from exc
    item.stock = None


def _row(*, item: SupplierItem) -> FeedProduct:
    """Return the item as the feed row it was imported from."""
    return FeedProduct(
        sku=item.sku,
        name=item.name,
        cost_price=item.cost_price,
        quantity=item.quantity,
        weight_grams=item.weight_grams,
        height_mm=item.height_mm,
        width_mm=item.width_mm,
        depth_mm=item.depth_mm,
        pieces_per_carton=item.pieces_per_carton,
        image_urls=tuple(item.image_urls),
    )


def _variants_for_rows(
    *, rows: list[FeedProduct], feed: SupplierFeed
) -> list[ProductVariant]:
    """Return one variant per row, matched by prefixed sku or bulk-created."""
    skus = [feed.sku_prefix + row.sku for row in rows]
    variants = ProductVariant.objects.in_bulk(skus, field_name="sku")
    missing = [row for row, sku in zip(rows, skus, strict=True) if sku not in variants]
    for variant in _create_variants(rows=missing, feed=feed):
        variants[variant.sku] = variant
    return [variants[sku] for sku in skus]


def _create_variants(
    *, rows: list[FeedProduct], feed: SupplierFeed
) -> list[ProductVariant]:
    """Bulk-create a default variant per row, bypassing create_variant."""
    products = _products_for_rows(rows=rows, feed=feed)
    return ProductVariant.objects.bulk_create(
        [
            _variant(product=product, row=row, feed=feed)
            for product, row in zip(products, rows, strict=True)
        ]
    )


def _products_for_rows(*, rows: list[FeedProduct], feed: SupplierFeed) -> list[Product]:
    """Bulk-create one product per row, with a slug made from its name."""
    slugs = get_free_product_slugs(names=[row.name for row in rows])
    return Product.objects.bulk_create(
        [
            Product(product_type_id=feed.product_type_id, name=row.name, slug=slug)
            for row, slug in zip(rows, slugs, strict=True)
        ]
    )


def _variant(
    *, product: Product, row: FeedProduct, feed: SupplierFeed
) -> ProductVariant:
    """Build an unsaved default variant; freight-only without a parcel weight."""
    return ProductVariant(
        product=product,
        sku=feed.sku_prefix + row.sku,
        is_default=True,
        price=retail_price(cost_price=quantize(row.cost_price), feed=feed),
        is_freight_only=(
            row.weight_grams is None or row.weight_grams > PARCEL_MAX_WEIGHT_GRAMS
        ),
        weight_grams=row.weight_grams,
        height_mm=row.height_mm,
        width_mm=row.width_mm,
        depth_mm=row.depth_mm,
    )


def _stock(
    *, variant: ProductVariant, row: FeedProduct, feed: SupplierFeed, is_active: bool
) -> SupplierStock:
    """Build an unsaved SupplierStock for the variant from the feed row."""
    cost_price = quantize(row.cost_price)
    return SupplierStock(
        supplier_id=feed.supplier_id,
        feed=feed,
        variant=variant,
        supplier_sku=row.sku,
        cost_price=cost_price,
        quantity=row.quantity,
        feed_quantity=row.quantity,
        feed_price=retail_price(cost_price=cost_price, feed=feed),
        pieces_per_carton=row.pieces_per_carton,
        is_active=is_active,
    )


def _movement(
    *, stock: SupplierStock, quantity_delta: int, reference: str
) -> StockMovement:
    """Build an unsaved IMPORT movement with the given reference."""
    return StockMovement(
        stock=stock,
        quantity_delta=quantity_delta,
        reason=Reason.IMPORT,
        reference=reference,
    )


def _queue_images(*, product_id: int, urls: tuple[str, ...]) -> None:
    """Queue a download_product_image_task per URL on commit; position is the index."""
    for position, url in enumerate(urls):
        enqueue_on_commit(
            download_product_image_task,
            product_id=product_id,
            url=url,
            position=position,
        )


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
