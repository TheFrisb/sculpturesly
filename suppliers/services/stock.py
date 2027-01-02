from collections import Counter
from collections.abc import Iterable

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from suppliers.exceptions import InsufficientStockError
from suppliers.models import (
    StockMovement,
    SupplierStock,
)

Reason = StockMovement.Reason


def adjust_stock(
    *,
    stock: SupplierStock,
    quantity_delta: int = 0,
    allocated_delta: int = 0,
    reason: str,
    reference: str = "",
    user: User | None = None,
) -> SupplierStock:
    """Apply quantity and allocation deltas to a stock row and record the movement.

    Args:
        stock: Row to change; it is re-fetched and locked, so use the returned one.
        reason: StockMovement.Reason value.
        reference: What caused the change, e.g. "order:42".

    Raises:
        InsufficientStockError: when quantity or allocated would go negative or
            allocated would exceed quantity.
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
    """Set a stock row's on-hand quantity and record the movement.

    Returns the re-fetched row, like adjust_stock.

    Raises:
        InsufficientStockError: when quantity is negative or below the allocated
            quantity.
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
    """Reserve units of a stock row.

    Returns the re-fetched row, like adjust_stock.

    Raises:
        InsufficientStockError: when allocated would exceed quantity.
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
    """Release reserved units of a stock row.

    Also removes on-hand units above feed_quantity that only covered the reservation.
    On-hand quantity is unchanged for a stock without a feed_quantity. Returns the
    re-fetched row, like adjust_stock.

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


def allocate_stocks(
    *, items: Iterable[tuple[SupplierStock, int]], reference: str = ""
) -> None:
    """Reserve units of several stock rows at once, as allocate_stock does for one.

    Args:
        items: Each stock row with the units to reserve.

    Raises:
        InsufficientStockError: when allocated would exceed quantity on one of them;
            nothing is reserved then.
    """
    _reserve_units(items=items, sign=1, reason=Reason.ALLOCATE, reference=reference)


def deallocate_stocks(
    *, items: Iterable[tuple[SupplierStock, int]], reference: str = ""
) -> None:
    """Release units of several stock rows at once, as deallocate_stock does for one.

    Args:
        items: Each stock row with the units to release.

    Raises:
        InsufficientStockError: when the units exceed the allocated ones on one of
            them; nothing is released then.
    """
    _reserve_units(items=items, sign=-1, reason=Reason.DEALLOCATE, reference=reference)


def _reserve_units(
    *,
    items: Iterable[tuple[SupplierStock, int]],
    sign: int,
    reason: str,
    reference: str,
) -> None:
    """Lock the stock rows in primary key order, change them and record each movement.

    Args:
        sign: 1 to reserve the units, -1 to release them.
    """
    units: Counter[int] = Counter()
    for stock, quantity in items:
        units[stock.pk] += quantity
    if not units:
        return
    with transaction.atomic():
        rows = list(
            SupplierStock.objects.select_for_update()
            .filter(pk__in=units)
            .order_by("pk")
        )
        movements = []
        now = timezone.now()
        for locked in rows:
            allocated_delta = sign * units[locked.pk]
            quantity_delta = 0
            if sign < 0:
                quantity_delta = -_unbacked_units(
                    stock=locked, released=units[locked.pk]
                )
            quantity = locked.quantity + quantity_delta
            allocated = locked.quantity_allocated + allocated_delta
            if quantity < 0 or allocated < 0 or allocated > quantity:
                raise InsufficientStockError(stock=locked)
            locked.quantity = quantity
            locked.quantity_allocated = allocated
            locked.last_updated_at = now
            movements.append(
                StockMovement(
                    stock=locked,
                    quantity_delta=quantity_delta,
                    allocated_delta=allocated_delta,
                    reason=reason,
                    reference=reference,
                )
            )
        SupplierStock.objects.bulk_update(
            rows, ["quantity", "quantity_allocated", "last_updated_at"]
        )
        StockMovement.objects.bulk_create(movements)


def _unbacked_units(*, stock: SupplierStock, released: int) -> int:
    """Return on-hand units covered by neither the feed nor the remaining allocation."""
    if stock.feed_quantity is None:
        return 0
    backed = max(stock.feed_quantity, stock.quantity_allocated - released)
    return max(stock.quantity - backed, 0)


def fulfill_stock(
    *, stock: SupplierStock, quantity: int, reference: str = ""
) -> SupplierStock:
    """Consume reserved units on shipment, lowering both quantity and allocation.

    Returns the re-fetched row, like adjust_stock.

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
