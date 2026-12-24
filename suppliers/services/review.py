import logging
from collections import defaultdict
from collections.abc import Iterable

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from catalog.models import Product, ProductVariant
from catalog.services import get_free_product_slugs
from catalog.tasks import download_product_image_task
from common.money import quantize
from common.tasks import enqueue_on_commit
from suppliers.exceptions import (
    ItemConflictError,
    ItemHasNoFeedError,
    ItemHasProductError,
    ItemProductInUseError,
)
from suppliers.feeds.base import FeedProduct
from suppliers.models import (
    StockMovement,
    SupplierFeed,
    SupplierItem,
    SupplierStock,
)
from suppliers.services.pricing import retail_price

logger = logging.getLogger(__name__)
Reason = StockMovement.Reason
Status = SupplierItem.Status
PARCEL_MAX_WEIGHT_GRAMS = 30_000


def review_items(
    *, items: Iterable[SupplierItem], status: str, download_photos: bool = True
) -> list[SupplierItem]:
    """Set the status of supplier items and create or delete their products.

    Accepting an item without a stock links the stock row with its sku, or makes one
    for the variant with its prefixed sku, creating that variant and an unpublished
    product when there is none. Rejecting an item deletes its product, which must be
    unmodified since the import; photo files stay in storage.

    Args:
        items: Items to decide; re-fetched and row-locked in pk order.
        status: SupplierItem.Status value to set.
        download_photos: Queue downloads of the feed's photos for new stocks.

    Returns:
        The locked, re-fetched items, not the passed instances.

    Raises:
        ItemHasNoFeedError: when an accepted item has no feed and no stock.
        ItemHasProductError: when a decided item with a product is set to undecided.
        ItemProductInUseError: when a rejected item's product was published,
            written or given another variant, or a protected row refers to it.
        ItemConflictError: when the variant with an accepted item's prefixed sku
            already has a stock of the supplier, or its sku was taken meanwhile.
    """
    items = list(items)
    deleted = []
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
                link_stocks(items=locked)
                _create_products(
                    items=[item for item in locked if item.stock_id is None],
                    download_photos=download_photos,
                )
            elif status == Status.REJECTED:
                for item in locked:
                    if item.stock_id is not None:
                        deleted.append(_delete_product(item=item))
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
    logger.info(
        "Supplier item(s) marked %s: %s; products deleted: %s",
        status,
        ", ".join(str(item.pk) for item in locked),
        ", ".join(map(str, deleted)) or "none",
    )
    return locked


def undo_item_decision(*, item: SupplierItem) -> SupplierItem:
    """Reset a decided item to undecided.

    An accepted item is rejected first, which deletes its product.

    Args:
        item: Item to undo; its status is read from the instance, then the row is
            re-fetched and locked.

    Returns:
        The locked, re-fetched item.

    Raises:
        ItemProductInUseError: when the accepted item's product was published,
            written or given another variant, or a protected row refers to it.
        ItemHasProductError: when a rejected item got a stock since.
    """
    with transaction.atomic():
        if item.status == Status.ACCEPTED:
            review_items(items=[item], status=Status.REJECTED)
        [undone] = review_items(items=[item], status=Status.UNDECIDED)
    return undone


def check_item_status(*, item: SupplierItem, status: str) -> None:
    """Check that an item may be given status.

    Args:
        item: Item to check, with its current status, feed and stock.
        status: SupplierItem.Status value to check.

    Raises:
        ItemHasNoFeedError: when an accepted item has no feed and no stock.
        ItemHasProductError: when a decided item with a product is set to undecided.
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


def link_stocks(*, items: list[SupplierItem]) -> list[SupplierItem]:
    """Link stock-less items to the unlinked stock rows with their sku, in memory.

    Returns:
        The items that got a stock, each with its feed, variant and product loaded.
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


def _create_products(*, items: list[SupplierItem], download_photos: bool) -> None:
    """Create a stock per item and link it in memory.

    The stock goes on the variant with the item's prefixed sku, created with an
    unpublished product when there is none, and takes the item's active flag. Writes
    an IMPORT movement for each non-zero quantity.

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
                build_movement(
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
                queue_images(product_id=stock.variant.product_id, urls=row.image_urls)


def _delete_product(*, item: SupplierItem) -> int:
    """Delete the product of the item's stock and unlink the item in memory.

    Returns:
        The id of the deleted product.

    Raises:
        ItemProductInUseError: when a protected row refers to the product.
    """
    product = item.stock.variant.product
    product_id = product.pk
    try:
        product.delete()
    except ProtectedError as exc:
        raise ItemProductInUseError(item=item) from exc
    item.stock = None
    return product_id


def _row(*, item: SupplierItem) -> FeedProduct:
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
    products = _products_for_rows(rows=rows, feed=feed)
    return ProductVariant.objects.bulk_create(
        [
            _variant(product=product, row=row, feed=feed)
            for product, row in zip(products, rows, strict=True)
        ]
    )


def _products_for_rows(*, rows: list[FeedProduct], feed: SupplierFeed) -> list[Product]:
    """Bulk-create one product per row, with a slug derived from its name."""
    slugs = get_free_product_slugs(names=[row.name for row in rows])
    return Product.objects.bulk_create(
        [
            Product(product_type_id=feed.product_type_id, name=row.name, slug=slug)
            for row, slug in zip(rows, slugs, strict=True)
        ]
    )


def set_variant_weight(*, variant: ProductVariant, weight_grams: int) -> ProductVariant:
    """Store a variant's weight, which decides whether it travels as a parcel."""
    variant.weight_grams = weight_grams
    variant.is_freight_only = weight_grams > PARCEL_MAX_WEIGHT_GRAMS
    variant.save(update_fields=["weight_grams", "is_freight_only", "last_updated_at"])
    logger.info("Variant %s weighs %s g", variant.pk, weight_grams)
    return variant


def _variant(
    *, product: Product, row: FeedProduct, feed: SupplierFeed
) -> ProductVariant:
    """Build an unsaved default variant; freight-only if too heavy or weight unknown."""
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


def build_movement(
    *, stock: SupplierStock, quantity_delta: int, reference: str
) -> StockMovement:
    """Build an unsaved IMPORT movement with the given reference."""
    return StockMovement(
        stock=stock,
        quantity_delta=quantity_delta,
        reason=Reason.IMPORT,
        reference=reference,
    )


def queue_images(*, product_id: int, urls: tuple[str, ...]) -> None:
    """Queue a download task per URL on commit; a URL's index is its photo position."""
    for position, url in enumerate(urls):
        enqueue_on_commit(
            download_product_image_task,
            product_id=product_id,
            url=url,
            position=position,
        )
