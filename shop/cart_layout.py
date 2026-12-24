from dataclasses import dataclass, field
from datetime import datetime

from cart.selectors import CartSummaryLine
from catalog.models import ProductVariant
from quotes.selectors import CartOffer
from shipping.selectors import needs_delivery_quote


@dataclass(frozen=True, slots=True)
class RemovedLine:
    """A cart line that was just deleted, with what it takes to put it back."""

    pk: int
    variant: ProductVariant
    quantity: int
    added_at: datetime


@dataclass(frozen=True, slots=True)
class CartRow:
    """One row of the cart: a line, or the place of a line that was just removed."""

    pk: int
    added_at: datetime
    priced: CartSummaryLine | None = None
    removed: RemovedLine | None = None

    @property
    def is_gone(self) -> bool:
        """Whether the piece sold out or is no longer for sale."""
        return self.priced is not None and self.priced.available == 0


@dataclass(frozen=True, slots=True)
class CartLayout:
    """How the cart is laid out: the newest row first, and what is gone last.

    rows holds every row. ready, waiting and gone split them between the pieces that can
    be ordered now, those that need a delivery price first and those that cannot be
    bought any more, and are all empty unless the cart holds pieces of the first two.
    """

    rows: list[CartRow] = field(default_factory=list)
    ready: list[CartRow] = field(default_factory=list)
    waiting: list[CartRow] = field(default_factory=list)
    gone: list[CartRow] = field(default_factory=list)
    is_empty: bool = True

    @property
    def is_alone(self) -> bool:
        """Whether one piece that can be bought is all there is to show."""
        only = self.rows[0] if len(self.rows) == 1 else None
        return only is not None and only.priced is not None and not only.is_gone


def get_cart_layout(*, offer: CartOffer, removed: RemovedLine | None) -> CartLayout:
    """Arrange the pieces of a cart, with a piece just removed kept in its place."""
    lines = offer.lines + offer.summary.sold_out
    rows = [
        CartRow(pk=priced.line.pk, added_at=priced.line.created_at, priced=priced)
        for priced in lines
    ]
    if removed is not None:
        rows.append(CartRow(pk=removed.pk, added_at=removed.added_at, removed=removed))
    rows.sort(key=lambda row: (row.is_gone, -row.added_at.timestamp(), -row.pk))
    if not (offer.can_order and offer.summary.waiting):
        return CartLayout(rows=rows, is_empty=not lines)
    return CartLayout(
        rows=rows,
        ready=[row for row in rows if not row.is_gone and not _waits(row)],
        waiting=[row for row in rows if not row.is_gone and _waits(row)],
        gone=[row for row in rows if row.is_gone],
        is_empty=False,
    )


def _waits(row: CartRow) -> bool:
    """Return whether the piece of a row has no delivery price online."""
    piece = row.priced.line if row.priced else row.removed
    return piece is not None and needs_delivery_quote(variant=piece.variant)
