from dataclasses import dataclass, field
from decimal import Decimal

from cart.models import Cart, CartLine
from common.money import ZERO, quantize
from suppliers.selectors import get_available_quantities


@dataclass(frozen=True, slots=True)
class CartSummaryLine:
    """One cart line priced at the variant's current price.

    available is the sellable units, None for no limit and 0 when unpublished.
    """

    line: CartLine
    unit_price: Decimal
    total: Decimal
    available: int | None

    @property
    def shortage(self) -> int:
        """Units of the line's quantity that stock cannot cover."""
        if self.available is None:
            return 0
        return max(self.line.quantity - self.available, 0)


@dataclass(frozen=True, slots=True)
class CartSummary:
    """Priced lines of a cart with its unit count and VAT-inclusive subtotal."""

    lines: list[CartSummaryLine] = field(default_factory=list)
    quantity: int = 0
    subtotal: Decimal = ZERO

    @property
    def is_purchasable(self) -> bool:
        """Whether the cart has lines and stock covers every one of them."""
        return bool(self.lines) and not any(line.shortage for line in self.lines)


def get_cart_summary(*, cart: Cart | None) -> CartSummary:
    """Price the cart's lines and check them against stock in three queries.

    Use wherever a cart is shown or totalled: the drawer, checkout and place_order;
    prices are never taken from the browser.

    Args:
        cart: Cart to summarise; None, a visitor without a cart, gives an empty
            summary.

    Returns:
        A CartSummary with lines in the order they were added; each line's variant,
        product, product type and product images are loaded.
    """
    if cart is None:
        return CartSummary()
    cart_lines = list(
        CartLine.objects.filter(cart=cart)
        .select_related("variant__product__product_type")
        .prefetch_related("variant__product__images")
        .order_by("pk")
    )
    available = get_available_quantities(variants=[line.variant for line in cart_lines])
    lines = [
        CartSummaryLine(
            line=line,
            unit_price=line.variant.price,
            total=quantize(line.variant.price * line.quantity),
            available=(
                available[line.variant_id] if line.variant.product.is_published else 0
            ),
        )
        for line in cart_lines
    ]
    return CartSummary(
        lines=lines,
        quantity=sum(line.line.quantity for line in lines),
        subtotal=sum((line.total for line in lines), ZERO),
    )
