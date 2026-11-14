from collections.abc import Generator, Iterable
from contextlib import contextmanager
from decimal import Decimal
from itertools import batched
from pathlib import Path
from typing import BinaryIO

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import User
from catalog.models import Product, ProductImage, ProductVariant
from catalog.tasks import download_product_image_task
from common.money import quantize
from common.tasks import enqueue_on_commit
from suppliers.feeds import get_feed_parser
from suppliers.feeds.base import FeedProduct
from suppliers.models import (
    StockMovement,
    Supplier,
    SupplierFeed,
    SupplierFeedRun,
    SupplierStock,
)

Reason = StockMovement.Reason
BATCH_SIZE = 500
MAX_DEACTIVATED_PERCENT = 20
MAX_COST_JUMP_PERCENT = 50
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

    Use for manual corrections; the admin goes through set_stock_quantity and order
    flows through the allocate/deallocate/fulfill wrappers.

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
        ValidationError: insufficient_stock when quantity or allocated would go
            negative or allocated would exceed quantity.
    """
    with transaction.atomic():
        locked = SupplierStock.objects.select_for_update().get(pk=stock.pk)
        quantity = locked.quantity + quantity_delta
        allocated = locked.quantity_allocated + allocated_delta
        if quantity < 0 or allocated < 0 or allocated > quantity:
            raise ValidationError(
                "Insufficient stock for %(stock)s.",
                code="insufficient_stock",
                params={"stock": locked},
            )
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

    Use from the admin change form or data fixes; the delta is computed against
    the locked row.

    Args:
        stock: Row to change; re-fetched and row-locked inside the call.
        quantity: New on-hand quantity.
        reason: Movement reason, MANUAL by default.
        reference: Movement reference.
        user: Stored as the movement's created_by.

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        ValidationError: insufficient_stock when quantity is negative or below the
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

    Use from place_order inside its transaction for variants that track inventory.

    Args:
        stock: Row to reserve against; re-fetched and row-locked.
        quantity: Units to reserve.
        reference: Movement reference, e.g. "order:42".

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        ValidationError: insufficient_stock if allocated would exceed quantity.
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

    Use from cancel_order inside its transaction to release what place_order reserved.
    Units the import kept only to cover the reservation go with it; on-hand quantity
    of a stock without a feed_quantity never changes.

    Args:
        stock: Row to release on; re-fetched and row-locked.
        quantity: Units to release.
        reference: Movement reference, e.g. "order:42".

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        ValidationError: insufficient_stock when quantity exceeds the allocated units.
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

    Use from ship_fulfillment inside its transaction; the units must already be
    allocated.

    Args:
        stock: Row to consume from; re-fetched and row-locked.
        quantity: Units shipped.
        reference: Movement reference, e.g. "fulfillment:7".

    Returns:
        The locked, re-fetched SupplierStock, not the passed instance.

    Raises:
        ValidationError: insufficient_stock when quantity exceeds the allocated units.
    """
    return adjust_stock(
        stock=stock,
        quantity_delta=-quantity,
        allocated_delta=-quantity,
        reason=Reason.FULFILL,
        reference=reference,
    )


def import_feed(
    *,
    feed: SupplierFeed,
    source: BinaryIO,
    dry_run: bool = False,
    force: bool = False,
) -> SupplierFeedRun:
    """Import a feed: upsert stocks, deactivate unseen ones, queue image downloads.

    Use from the import_supplier_feed command, outside any transaction: the run row
    and each 500-row batch commit separately, so earlier batches survive a later
    failure, which is saved on the run as FAILED and re-raised.

    Args:
        feed: Feed to import; a new sku gets a product, variant and stock under the
            feed's sku prefix, product type and price multiplier. A sku whose active
            stock belongs to a feed of equal or better priority is skipped.
        source: Open binary file; its basename is stored as the run's source.
        dry_run: Roll everything back at the end, dropping queued image downloads.
        force: Allow deactivating more than MAX_DEACTIVATED_PERCENT of the feed's
            active stocks.

    Returns:
        The finished SupplierFeedRun with its counters; after a dry run the row no
        longer exists in the database.

    Raises:
        ValidationError: unknown_parser when feed.parser is not configured.
        ValidationError: too_many_deactivations when force is off and the feed drops
            too many active stocks; stock already imported stays, nothing deactivates.
        ValidationError: raised by the parser, e.g. unknown_stock_status.
        ImportError: when the configured parser class cannot be imported.
        xml.etree.ElementTree.ParseError: on malformed XML, raised mid-import.
        IntegrityError: on a conflicting product slug or variant sku.
    """
    if not dry_run:
        return _import_feed(feed=feed, source=source, force=force)
    with transaction.atomic():
        run = _import_feed(feed=feed, source=source, force=force)
        transaction.set_rollback(True)
    return run


def _import_feed(
    *, feed: SupplierFeed, source: BinaryIO, force: bool
) -> SupplierFeedRun:
    """Create the run row and import; on any error or interrupt save it as FAILED."""
    run = SupplierFeedRun.objects.create(feed=feed, source=_source_name(source))
    try:
        rows = get_feed_parser(feed.parser).parse(source)
        seen_ids = _import_rows(run=run, rows=rows)
        run.deactivated_count = _deactivate_missing(
            feed=feed, seen_ids=seen_ids, force=force
        )
    except BaseException as exc:
        run.status = SupplierFeedRun.Status.FAILED
        run.error = _error_text(exc)
        _finish_run(run=run)
        raise
    run.status = SupplierFeedRun.Status.SUCCEEDED
    return _finish_run(run=run)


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
    return run


def _import_rows(*, run: SupplierFeedRun, rows: Iterable[FeedProduct]) -> set[int]:
    """Import rows in BATCH_SIZE batches, each committed in its own transaction.

    Returns:
        The pks of every stock the rows created or updated.
    """
    existing = _existing_stock_ids(supplier=run.feed.supplier)
    seen_ids = set()
    for batch in batched(rows, BATCH_SIZE, strict=False):
        with _atomic_batch(run=run):
            stocks = _import_batch(run=run, batch=batch, existing=existing)
            seen_ids.update(stock.pk for stock in stocks)
    return seen_ids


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


def _existing_stock_ids(*, supplier: Supplier) -> dict[str, int]:
    """Map supplier_sku to stock pk across all of the supplier's feeds."""
    stocks = SupplierStock.objects.filter(supplier=supplier).exclude(supplier_sku="")
    return dict(stocks.values_list("supplier_sku", "pk"))


def _import_batch(
    *, run: SupplierFeedRun, batch: tuple[FeedProduct, ...], existing: dict[str, int]
) -> list[SupplierStock]:
    """Count invalid rows, update known skus and create the rest; last duplicate wins.

    Returns:
        The updated then created stocks, without skipped ones; existing gains the
        newly created skus.
    """
    rows = [row for row in batch if _is_valid(row)]
    run.invalid_count += len(batch) - len(rows)
    updates = {existing[row.sku]: row for row in rows if row.sku in existing}
    creates = {row.sku: row for row in rows if row.sku not in existing}
    updated = _update_stocks(run=run, rows=updates)
    created = _create_stocks(run=run, rows=list(creates.values()))
    stocks = updated + created
    existing.update({stock.supplier_sku: stock.pk for stock in stocks})
    return stocks


def _is_valid(row: FeedProduct) -> bool:
    """Return whether the row has a sku and a positive cost price."""
    return bool(row.sku) and row.cost_price > 0


def _update_stocks(
    *, run: SupplierFeedRun, rows: dict[int, FeedProduct]
) -> list[SupplierStock]:
    """Lock and bulk-update stocks from rows, reactivating them under the run's feed.

    Returns:
        Every locked stock the run's feed may claim, changed or not; stocks left to
        another feed are counted as skipped. Quantity never drops below
        quantity_allocated, feed_quantity and feed_price keep the feed's own figures
        and each quantity change writes an IMPORT movement; variants still at the
        last feed price are re-priced, prices not above cost add a run warning and
        image downloads are queued for products without images.
    """
    feed = run.feed
    locked = list(_lock_stocks(ids=list(rows)))
    stocks = [stock for stock in locked if not _is_outranked(stock=stock, feed=feed)]
    run.skipped_count += len(locked) - len(stocks)
    changed, variants, movements = [], [], []
    for stock in stocks:
        row = rows[stock.pk]
        new_cost = quantize(row.cost_price)
        feed_price = _retail_price(cost_price=new_cost, feed=feed)
        quantity = max(row.quantity, stock.quantity_allocated)
        if variant := _repriced_variant(
            run=run, stock=stock, new_cost=new_cost, feed_price=feed_price
        ):
            variants.append(variant)
        if stock.variant.price <= new_cost:
            run.price_warnings.append(
                f"{stock.variant.sku}: price {stock.variant.price} "
                f"is not above cost {new_cost}"
            )
        if quantity != stock.quantity:
            movements.append(
                _movement(
                    run=run, stock=stock, quantity_delta=quantity - stock.quantity
                )
            )
        if not stock.has_images:
            _queue_images(product=stock.variant.product, urls=row.image_urls)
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
    run.updated_count += len(changed)
    run.unchanged_count += len(stocks) - len(changed)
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


def _is_outranked(*, stock: SupplierStock, feed: SupplierFeed) -> bool:
    """Return whether another feed of equal or better priority owns the active stock."""
    owner = stock.feed
    return (
        owner is not None
        and owner.pk != feed.pk
        and stock.is_active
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


def _repriced_variant(
    *,
    run: SupplierFeedRun,
    stock: SupplierStock,
    new_cost: Decimal,
    feed_price: Decimal,
) -> ProductVariant | None:
    """Re-price the stock's variant in memory while it still has the last feed price.

    Returns:
        The variant with price and last_updated_at set, or None when the price was
        edited, already equals feed_price or compare_at_price is set. A cost change
        above MAX_COST_JUMP_PERCENT within the same feed also returns None, adding a
        run warning.
    """
    variant, old_cost = stock.variant, stock.cost_price
    if variant.compare_at_price is not None or variant.price != stock.feed_price:
        return None
    if variant.price == feed_price:
        return None
    if (
        stock.feed_id == run.feed.pk
        and old_cost is not None
        and abs(new_cost - old_cost) * 100 > old_cost * MAX_COST_JUMP_PERCENT
    ):
        run.price_warnings.append(
            f"{variant.sku}: price {variant.price} held, "
            f"cost jumped {old_cost} -> {new_cost}"
        )
        return None
    variant.price = feed_price
    variant.last_updated_at = timezone.now()
    return variant


def _retail_price(*, cost_price: Decimal, feed: SupplierFeed) -> Decimal:
    """Return cost_price times feed.price_multiplier, quantized to 2 places."""
    return quantize(cost_price * feed.price_multiplier)


def _create_stocks(
    *, run: SupplierFeedRun, rows: list[FeedProduct]
) -> list[SupplierStock]:
    """Bulk-create stocks for new skus, matching or creating variants and products.

    Returns:
        The created stocks; an IMPORT movement is written for each non-zero quantity.
    """
    feed = run.feed
    variants = _variants_for_rows(rows=rows, feed=feed)
    stocks = SupplierStock.objects.bulk_create(
        [
            _stock(variant=variant, row=row, feed=feed)
            for variant, row in zip(variants, rows, strict=True)
        ]
    )
    StockMovement.objects.bulk_create(
        [
            _movement(run=run, stock=stock, quantity_delta=stock.quantity)
            for stock in stocks
            if stock.quantity
        ]
    )
    run.created_count += len(stocks)
    return stocks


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
    """Bulk-create a variant per row, bypassing create_variant, and queue images."""
    products = _products_for_rows(rows=rows, feed=feed)
    variants = ProductVariant.objects.bulk_create(
        [
            _variant(product=product, row=row, feed=feed)
            for product, row in zip(products, rows, strict=True)
        ]
    )
    for product, row in zip(products, rows, strict=True):
        _queue_images(product=product, urls=row.image_urls)
    return variants


def _products_for_rows(*, rows: list[FeedProduct], feed: SupplierFeed) -> list[Product]:
    """Return one product per row, matched by slug or bulk-created."""
    slugs = [_slug(row=row, feed=feed) for row in rows]
    products = Product.objects.in_bulk(slugs, field_name="slug")
    created = Product.objects.bulk_create(
        [
            _product(row=row, slug=slug, feed=feed)
            for row, slug in zip(rows, slugs, strict=True)
            if slug not in products
        ]
    )
    products.update({product.slug: product for product in created})
    return [products[slug] for slug in slugs]


def _slug(*, row: FeedProduct, feed: SupplierFeed) -> str:
    """Slugify the name plus prefixed sku; not truncated to the column's 255 chars."""
    return slugify(f"{row.name} {feed.sku_prefix}{row.sku}")


def _product(*, row: FeedProduct, slug: str, feed: SupplierFeed) -> Product:
    """Build an unsaved catalog Product for a feed row, not a parsed FeedProduct."""
    return Product(product_type_id=feed.product_type_id, name=row.name, slug=slug)


def _variant(
    *, product: Product, row: FeedProduct, feed: SupplierFeed
) -> ProductVariant:
    """Build an unsaved default variant; a row without weight is freight-only."""
    return ProductVariant(
        product=product,
        sku=feed.sku_prefix + row.sku,
        is_default=True,
        price=_retail_price(cost_price=quantize(row.cost_price), feed=feed),
        is_freight_only=row.weight_grams is None,
        weight_grams=row.weight_grams,
        height_mm=row.height_mm,
        width_mm=row.width_mm,
        depth_mm=row.depth_mm,
    )


def _stock(
    *, variant: ProductVariant, row: FeedProduct, feed: SupplierFeed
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
        feed_price=_retail_price(cost_price=cost_price, feed=feed),
        pieces_per_carton=row.pieces_per_carton,
    )


def _movement(
    *, run: SupplierFeedRun, stock: SupplierStock, quantity_delta: int
) -> StockMovement:
    """Build an unsaved IMPORT movement referencing the run."""
    return StockMovement(
        stock=stock,
        quantity_delta=quantity_delta,
        reason=Reason.IMPORT,
        reference=f"feed_run:{run.pk}",
    )


def _queue_images(*, product: Product, urls: tuple[str, ...]) -> None:
    """Queue a download_product_image_task per URL on commit; position is the index."""
    for position, url in enumerate(urls):
        enqueue_on_commit(
            download_product_image_task,
            product_id=product.pk,
            url=url,
            position=position,
        )


def _deactivate_missing(*, feed: SupplierFeed, seen_ids: set[int], force: bool) -> int:
    """Deactivate the feed's active stocks absent from seen_ids; return the count.

    Raises:
        ValidationError: too_many_deactivations when force is off and more than
            MAX_DEACTIVATED_PERCENT of the active stocks are absent.
    """
    active = SupplierStock.objects.filter(feed=feed, is_active=True)
    missing = active.exclude(pk__in=seen_ids)
    total, count = active.count(), missing.count()
    if not force and count * 100 > total * MAX_DEACTIVATED_PERCENT:
        raise ValidationError(
            "Import would deactivate %(count)s of %(total)s active stocks; "
            "use force if the feed really shrank.",
            code="too_many_deactivations",
            params={"count": count, "total": total},
        )
    return missing.update(is_active=False, last_updated_at=timezone.now())
