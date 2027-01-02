from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q, QuerySet, Sum
from django.utils import timezone

from catalog.models import Product, ProductVariant
from catalog.selectors import FEATURED, list_products
from suppliers.models import Supplier, SupplierFeed, SupplierFeedRun, SupplierStock

FEED_RUN_MINUTES = 30


@dataclass(frozen=True, slots=True)
class AllocationItem:
    """Quantity of a variant to take from one stock row."""

    variant: ProductVariant
    stock: SupplierStock
    quantity: int


@dataclass(frozen=True, slots=True)
class AllocationPlan:
    """Stock picks for a set of lines and the uncovered units per variant pk."""

    items: list[AllocationItem] = field(default_factory=list)
    shortages: dict[int, int] = field(default_factory=dict)

    def by_supplier(self) -> dict[Supplier, list[AllocationItem]]:
        """Group items per Supplier, preserving plan order."""
        groups = defaultdict(list)
        for item in self.items:
            groups[item.stock.supplier].append(item)
        return dict(groups)


def get_allocation_plan(
    *, lines: Sequence[tuple[ProductVariant, int]], lock: bool = False
) -> AllocationPlan:
    """Plan which stock rows supply each shipping-required line, without writing.

    Candidates are ordered by supplier priority, supplier id and pk. A tracked line
    takes the first stock that covers it whole, else splits across stocks; an
    untracked line takes its first stock in full.

    Args:
        lines: (variant, quantity) pairs; lines whose product type needs no shipping
            are skipped.
        lock: Lock the candidate stock rows in pk order with select_for_update;
            requires an open transaction.

    Returns:
        The plan; shortages maps variant pk to the units still missing.
    """
    lines = [
        (variant, quantity)
        for variant, quantity in lines
        if variant.product.product_type.is_shipping_required
    ]
    stocks = (
        _stocks_for_sale()
        .filter(variant_id__in=[variant.pk for variant, _ in lines])
        .select_related("supplier")
        .order_by("pk")
    )
    if lock:
        stocks = stocks.select_for_update(of=("self",))
    by_variant = defaultdict(list)
    for stock in sorted(stocks, key=_priority):
        by_variant[stock.variant_id].append(stock)
    items, shortages = [], {}
    for variant, quantity in lines:
        candidates = by_variant.get(variant.pk, [])
        if not variant.track_inventory:
            if candidates:
                items.append(AllocationItem(variant, candidates[0], quantity))
            else:
                shortages[variant.pk] = quantity
            continue
        remaining = quantity
        covering = next(
            (stock for stock in candidates if stock.quantity_available >= remaining),
            None,
        )
        if covering is not None:
            items.append(AllocationItem(variant, covering, remaining))
            remaining = 0
        for stock in candidates:
            if remaining == 0:
                break
            take = min(remaining, stock.quantity_available)
            if take > 0:
                items.append(AllocationItem(variant, stock, take))
                remaining -= take
        if remaining:
            shortages[variant.pk] = remaining
    return AllocationPlan(items=items, shortages=shortages)


def get_available_quantities(
    *, variants: Iterable[ProductVariant]
) -> dict[int, int | None]:
    """Return the sellable units of each variant, in one query.

    Args:
        variants: Variants with product__product_type loaded.

    Returns:
        Variant pk to the unallocated units across active stocks of active suppliers.
        None means no limit: the product type needs no shipping, or the variant does
        not track inventory and has a stock row.
    """
    variants = list(variants)
    totals = dict(
        _stocks_for_sale()
        .filter(variant_id__in=[variant.pk for variant in variants])
        .values_list("variant_id")
        .annotate(total=Sum("quantity_available"))
        .order_by()
    )
    available = {}
    for variant in variants:
        if not variant.product.product_type.is_shipping_required:
            available[variant.pk] = None
        elif variant.track_inventory:
            available[variant.pk] = totals.get(variant.pk, 0)
        else:
            available[variant.pk] = None if variant.pk in totals else 0
    return available


def is_sellable(quantity: int | None) -> bool:
    """Return whether a quantity from get_available_quantities can be bought.

    Args:
        quantity: Units for sale; None means no limit.
    """
    return quantity is None or quantity > 0


def get_sold_out_variant(*, variant_id: int | None) -> ProductVariant | None:
    """Return the published variant with the given id if it is sold out.

    Returns:
        The variant with its product and product type, or None when variant_id is
        None, no such published variant exists or it is for sale.
    """
    if variant_id is None:
        return None
    variant = (
        ProductVariant.objects.filter(pk=variant_id, product__is_published=True)
        .select_related("product__product_type")
        .first()
    )
    if variant is None:
        return None
    if is_sellable(get_available_quantities(variants=[variant])[variant.pk]):
        return None
    return variant


def count_in_stock(*, products: QuerySet[Product]) -> int:
    """Return how many of the products can be bought."""
    return annotate_sold_out(products=products).filter(is_sold_out=False).count()


def list_first_in_stock(
    *, limit: int, excluded: Iterable[int] = ()
) -> QuerySet[Product]:
    """Return the first listed products in stock, as list_products gives them.

    Their ids are picked before prices and sizes are worked out, which for every
    product of the shop takes longer than the rest of the query.

    Args:
        excluded: The ids of products to leave out.
    """
    listed = Product.objects.filter(is_published=True, is_adult=False)
    picked = (
        annotate_sold_out(products=listed.exclude(pk__in=excluded))
        .filter(is_sold_out=False)
        .order_by(*FEATURED)
        .values("pk")[:limit]
    )
    return annotate_sold_out(products=list_products().filter(pk__in=picked))


def annotate_sold_out(*, products: QuerySet[Product]) -> QuerySet[Product]:
    """Annotate products with is_sold_out: no variant can be sold.

    Applies the rules of get_available_quantities: a product type that needs no
    shipping never sells out, a tracked variant needs unallocated units and an
    untracked one a stock row, both from active stocks of active suppliers.
    """
    sellable = _stocks_for_sale().filter(
        Q(quantity_available__gt=0) | Q(variant__track_inventory=False),
        variant__product=OuterRef("pk"),
    )
    return products.annotate(
        is_sold_out=Q(product_type__is_shipping_required=True) & ~Exists(sellable)
    )


def is_feed_import_running(*, feed: SupplierFeed | None = None) -> bool:
    """Return whether a feed import is in progress.

    Ignores runs older than FEED_RUN_MINUTES, which were interrupted without being
    marked as ended.

    Args:
        feed: Restrict the check to this feed; None checks all feeds.
    """
    runs = SupplierFeedRun.objects.filter(
        status=SupplierFeedRun.Status.RUNNING,
        created_at__gte=timezone.now() - timedelta(minutes=FEED_RUN_MINUTES),
    )
    if feed is not None:
        runs = runs.filter(feed=feed)
    return runs.exists()


def _stocks_for_sale() -> QuerySet[SupplierStock]:
    """Return the active stock rows of active suppliers."""
    return SupplierStock.objects.filter(is_active=True, supplier__is_active=True)


def _priority(stock: SupplierStock) -> tuple[int, int, int]:
    return (stock.supplier.priority, stock.supplier_id, stock.pk)
