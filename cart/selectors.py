from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Prefetch

from cart.models import Cart, CartLine
from catalog.models import AttributeValue
from catalog.selectors import MATERIAL_SLUG
from common.exceptions import BusinessError
from common.money import ZERO, quantize
from discounts.models import Voucher
from discounts.selectors import get_voucher_discount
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
class CartDiscount:
    """The cart's discount code, checked against its pieces.

    amount is what the voucher takes off the subtotal. error is the rule the code
    breaks now, such as an end that passed or a subtotal under the minimum; the
    code then takes nothing off, and the order cannot be placed with it.
    """

    code: str
    voucher: Voucher | None = None
    amount: Decimal = ZERO
    error: BusinessError | None = None


@dataclass(frozen=True, slots=True)
class CartSummary:
    """Priced lines of a cart: unit count, VAT-inclusive subtotal and discount."""

    lines: list[CartSummaryLine] = field(default_factory=list)
    quantity: int = 0
    subtotal: Decimal = ZERO
    discount: CartDiscount | None = None

    @property
    def is_purchasable(self) -> bool:
        """Whether the cart has lines and stock covers every one of them."""
        return bool(self.lines) and not any(line.shortage for line in self.lines)

    @property
    def discounted_subtotal(self) -> Decimal:
        """The subtotal less the discount: what the pieces cost before delivery."""
        return self.subtotal - (self.discount.amount if self.discount else ZERO)


@dataclass(frozen=True, slots=True)
class CartTotals:
    """A cart's stock plan, its delivery quote and the total the customer pays."""

    plan: AllocationPlan
    shipping: ShippingQuote
    total: Decimal


def get_cart_summary(*, cart: Cart | None, lock: bool = False) -> CartSummary:
    """Price the cart's lines, check them against stock and check its discount code.

    Use wherever a cart is shown or totalled: the drawer, checkout and place_order;
    prices are never taken from the browser. Four queries, and up to four more
    when the cart has lines and a discount code.

    Args:
        cart: Cart to summarise; None, a visitor without a cart, gives an empty
            summary.
        lock: Lock the row of the code's voucher; place_order passes True inside
            its transaction.

    Returns:
        A CartSummary with lines in the order they were added; each line's variant,
        product, product type and product images are loaded, and the product's
        material values are loaded as materials. discount is None when the cart
        has no lines or no code.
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
    subtotal = sum((line.total for line in lines), ZERO)
    return CartSummary(
        lines=lines,
        quantity=sum(line.line.quantity for line in lines),
        subtotal=subtotal,
        discount=(
            _cart_discount(cart=cart, subtotal=subtotal, lock=lock)
            if lines and cart.discount_code
            else None
        ),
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
        A CartTotals whose total is the summary's subtotal less its discount plus
        the delivery price; check shipping.is_deliverable before showing it as
        payable.
    """
    plan = get_allocation_plan(
        lines=[(priced.line.variant, priced.line.quantity) for priced in summary.lines],
        lock=lock,
    )
    shipping = get_shipping_quote(plan=plan, country=country)
    return CartTotals(
        plan=plan,
        shipping=shipping,
        total=summary.discounted_subtotal + shipping.price,
    )


def _cart_discount(*, cart: Cart, subtotal: Decimal, lock: bool) -> CartDiscount:
    """Check the cart's code against its subtotal, keeping the rule it breaks."""
    user = cart.user
    try:
        discount = get_voucher_discount(
            code=cart.discount_code,
            subtotal=subtotal,
            user=user,
            email=cart.email or (user.email if user else ""),
            lock=lock,
        )
    except BusinessError as error:
        return CartDiscount(code=cart.discount_code, error=error)
    return CartDiscount(
        code=discount.voucher.code, voucher=discount.voucher, amount=discount.amount
    )
