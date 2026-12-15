from django.db import transaction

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
