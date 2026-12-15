from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q, QuerySet, Sum
from django.utils import timezone

from catalog.models import Product, ProductVariant
from suppliers.models import Supplier, SupplierFeed, SupplierFeedRun, SupplierStock

FEED_RUN_MINUTES = 30


@dataclass(frozen=True, slots=True)
class AllocationItem:
    """One stock row chosen to supply quantity units of a variant."""

    variant: ProductVariant
    stock: SupplierStock
    quantity: int


@dataclass(frozen=True, slots=True)
class AllocationPlan:
    """Stock picks for a set of lines plus the units no stock could cover."""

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
    """Plan which stock rows supply each shipping-required line; writes nothing.

    Args:
        lines: (variant, quantity) pairs; lines whose product type needs no shipping
            are skipped.
        lock: Lock the candidate stock rows with select_for_update; needs an open
            transaction.

    Returns:
        An AllocationPlan: candidates are ordered by supplier priority, supplier id,
        pk; a tracked line takes the first stock covering it whole, else splits
        across stocks; an untracked line takes its first stock in full; shortages
        maps variant pk to the units still missing.
    """
    lines = [
        (variant, quantity)
        for variant, quantity in lines
        if variant.product.product_type.is_shipping_required
    ]
    stocks = (
        SupplierStock.objects.filter(
            is_active=True,
            supplier__is_active=True,
            variant_id__in=[variant.pk for variant, _ in lines],
        )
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
    """Return the units each variant can currently be sold in, in one query.

    Args:
        variants: Variants with product__product_type loaded.

    Returns:
        Variant pk to the unallocated units across active stocks of active suppliers;
        None means no limit: the product type needs no shipping, or the variant does
        not track inventory and has a stock row.
    """
    variants = list(variants)
    totals = dict(
        SupplierStock.objects.filter(
            is_active=True,
            supplier__is_active=True,
            variant_id__in=[variant.pk for variant in variants],
        )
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
    """Tell whether a quantity from get_available_quantities can be bought.

    Args:
        quantity: Units for sale; None means no limit.
    """
    return quantity is None or quantity > 0


def get_sold_out_variant(*, variant_id: int | None) -> ProductVariant | None:
    """Return the published variant with that id while none of it can be bought.

    Args:
        variant_id: Id of the variant asked about; None finds nothing.

    Returns:
        The variant with its product and product type, or None when there is no
        such published variant or it is for sale.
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


def annotate_sold_out(*, products: QuerySet[Product]) -> QuerySet[Product]:
    """Annotate each product with is_sold_out: none of its variants can be sold.

    Args:
        products: Product queryset to annotate.

    Returns:
        The queryset with a boolean is_sold_out, following the rule of
        get_available_quantities: a product type that needs no shipping never sells
        out, a tracked variant needs unallocated units and an untracked one a stock
        row, both from active stocks of active suppliers.
    """
    sellable = SupplierStock.objects.filter(
        Q(quantity_available__gt=0) | Q(variant__track_inventory=False),
        variant__product=OuterRef("pk"),
        is_active=True,
        supplier__is_active=True,
    )
    return products.annotate(
        is_sold_out=Q(product_type__is_shipping_required=True) & ~Exists(sellable)
    )


def is_feed_import_running(*, feed: SupplierFeed | None = None) -> bool:
    """Return whether an import is under way.

    A run counts while it is marked running and started in the last
    FEED_RUN_MINUTES minutes; an older one was cut off without being marked.

    Args:
        feed: Look at this feed's runs only; every feed's when None.
    """
    runs = SupplierFeedRun.objects.filter(
        status=SupplierFeedRun.Status.RUNNING,
        created_at__gte=timezone.now() - timedelta(minutes=FEED_RUN_MINUTES),
    )
    if feed is not None:
        runs = runs.filter(feed=feed)
    return runs.exists()


def _priority(stock: SupplierStock) -> tuple[int, int, int]:
    """Sort key: supplier priority, then supplier id, then pk."""
    return (stock.supplier.priority, stock.supplier_id, stock.pk)
