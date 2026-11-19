from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Prefetch

from cart.models import Cart, CartLine
from catalog.models import AttributeValue
from catalog.selectors import MATERIAL_SLUG
from common.money import ZERO, quantize
from shipping.selectors import ShippingQuote, get_shipping_quote
from suppliers.selectors import (
    AllocationPlan,
    get_allocation_plan,
    get_available_quantities,
)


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


@dataclass(frozen=True, slots=True)
class CartTotals:
    """A cart's stock plan, its delivery quote and the total the customer pays."""

    plan: AllocationPlan
    shipping: ShippingQuote
    total: Decimal


def get_cart_summary(*, cart: Cart | None) -> CartSummary:
    """Price the cart's lines and check them against stock in four queries.

    Use wherever a cart is shown or totalled: the drawer, checkout and place_order;
    prices are never taken from the browser.

    Args:
        cart: Cart to summarise; None, a visitor without a cart, gives an empty
            summary.

    Returns:
        A CartSummary with lines in the order they were added; each line's variant,
        product, product type and product images are loaded, and the product's
        material values are loaded as materials.
    """
    if cart is None:
        return CartSummary()
    cart_lines = list(
        CartLine.objects.filter(cart=cart)
        .select_related("variant__product__product_type")
        .prefetch_related(
            "variant__product__images",
            Prefetch(
                "variant__product__attribute_values",
                queryset=AttributeValue.objects.filter(attribute__slug=MATERIAL_SLUG),
                to_attr="materials",
            ),
        )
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


def get_cart_totals(
    *, summary: CartSummary, country: str, lock: bool = False
) -> CartTotals:
    """Plan the cart's stock, quote its delivery to a country and total it.

    Use on the checkout page once the country is known, and from place_order with
    lock=True; two queries on top of the summary.

    Args:
        summary: Summary from get_cart_summary of the cart to total.
        country: Two-letter code of the destination country.
        lock: Lock the candidate stock rows; needs an open transaction.

    Returns:
        A CartTotals whose total is the summary's subtotal plus the delivery
        price; check shipping.is_deliverable before showing it as payable.
    """
    plan = get_allocation_plan(
        lines=[(priced.line.variant, priced.line.quantity) for priced in summary.lines],
        lock=lock,
    )
    shipping = get_shipping_quote(plan=plan, country=country)
    return CartTotals(
        plan=plan, shipping=shipping, total=summary.subtotal + shipping.price
    )
