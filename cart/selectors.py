from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from cart.models import Cart, CartLine
from catalog.selectors import prefetch_materials
from common.exceptions import BusinessError
from common.money import ZERO, quantize
from discounts.models import Voucher
from discounts.selectors import get_voucher_discount
from shipping.selectors import (
    AgreedDelivery,
    ShippingQuote,
    get_agreed_quote,
    get_shipping_quote,
    needs_delivery_quote,
)
from suppliers.selectors import (
    AllocationPlan,
    get_allocation_plan,
    get_available_quantities,
)


@dataclass(frozen=True, slots=True)
class CartSummaryLine:
    """Cart line at the variant's current price, or at the one agreed in a quote.

    available is the sellable units: None for no limit, 0 when unpublished.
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
    """The cart's discount code, validated against its lines.

    amount is deducted from the subtotal. error is the rule the code currently
    breaks; amount is then zero and place_order refuses the cart.
    """

    code: str
    voucher: Voucher | None = None
    amount: Decimal = ZERO
    error: BusinessError | None = None


@dataclass(frozen=True, slots=True)
class CartSummary:
    """Priced lines of a cart with unit count, VAT-inclusive subtotal and discount.

    waiting holds the lines left out because the checkout has no delivery price for
    them, sold_out those left out because none can be bought any more, and delivery the
    terms agreed in a quote, which replace the parcel rates.
    """

    lines: list[CartSummaryLine] = field(default_factory=list)
    quantity: int = 0
    subtotal: Decimal = ZERO
    discount: CartDiscount | None = None
    waiting: list[CartSummaryLine] = field(default_factory=list)
    sold_out: list[CartSummaryLine] = field(default_factory=list)
    delivery: AgreedDelivery | None = None

    @property
    def is_purchasable(self) -> bool:
        """Whether the cart has lines and stock covers every one of them."""
        return bool(self.lines) and not any(line.shortage for line in self.lines)

    @property
    def discounted_subtotal(self) -> Decimal:
        """The subtotal less the discount, before delivery."""
        return self.subtotal - (self.discount.amount if self.discount else ZERO)


@dataclass(frozen=True, slots=True)
class CartTotals:
    """Stock allocation plan, delivery quote and payable total of a cart."""

    plan: AllocationPlan
    shipping: ShippingQuote
    total: Decimal


def get_cart_email(*, cart: Cart) -> str:
    """Return the address an order from the cart goes to: its own, else its user's."""
    return cart.email or (cart.user.email if cart.user else "")


def get_cart_summary(
    *,
    cart: Cart | None,
    lock: bool = False,
    is_orderable: bool = False,
    leaves_sold_out: bool = False,
    priced: Sequence[CartSummaryLine] | None = None,
    is_shown: bool = True,
) -> CartSummary:
    """Price the cart's lines and validate them against stock and its discount code.

    Args:
        cart: Cart to summarise; None gives an empty summary.
        lock: Lock the voucher row of the code; needs an open transaction.
        is_orderable: Leave the lines without a delivery price online out of lines and
            subtotal, into waiting. An order is always priced this way.
        leaves_sold_out: Leave the lines of which none can be bought out of lines,
            waiting and subtotal, into sold_out. An order is never priced this way: it
            is refused instead, so that it cannot lose a piece unseen.
        priced: What price_cart_lines returned for the cart in this request, for a page
            that shows it more than once; None to read the lines here. An order is
            always priced with None.
        is_shown: As for price_cart_lines, when the lines are read here.

    Returns:
        A CartSummary with lines in the order they were added, each loaded as
        price_cart_lines does. discount is None when the cart has no lines or no code.
    """
    if cart is None:
        return CartSummary()
    lines = list(
        price_cart_lines(cart=cart, is_shown=is_shown) if priced is None else priced
    )
    sold_out = [priced for priced in lines if leaves_sold_out and priced.available == 0]
    lines = [priced for priced in lines if priced not in sold_out]
    waiting = [
        priced
        for priced in lines
        if is_orderable
        and priced.line.agreed_price is None
        and needs_delivery_quote(variant=priced.line.variant)
    ]
    lines = [priced for priced in lines if priced not in waiting]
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
        waiting=waiting,
        sold_out=sold_out,
        delivery=_agreed_delivery(cart=cart),
    )


def price_cart_lines(
    *, cart: Cart | None, is_shown: bool = True
) -> list[CartSummaryLine]:
    """Return the lines of a cart at their current price, with their stock.

    Each line's variant, product and product type are loaded.

    Args:
        is_shown: Load the product images too, and the product's material values as
            materials. False is for a service that reads only prices and names.
    """
    if cart is None:
        return []
    rows = (
        CartLine.objects.filter(cart=cart)
        .select_related("variant__product__product_type")
        .order_by("pk")
    )
    if is_shown:
        rows = rows.prefetch_related(
            "variant__product__images",
            prefetch_materials("variant__product__"),
        )
    cart_lines = list(rows)
    available = get_available_quantities(variants=[line.variant for line in cart_lines])
    return [
        CartSummaryLine(
            line=line,
            unit_price=_unit_price(line=line),
            total=quantize(_unit_price(line=line) * line.quantity),
            available=(
                available[line.variant_id] if line.variant.product.is_published else 0
            ),
        )
        for line in cart_lines
    ]


def get_cart_totals(
    *, summary: CartSummary, country: str, lock: bool = False
) -> CartTotals:
    """Allocate the cart's stock, quote its delivery to a country and total it.

    Args:
        summary: Summary from get_cart_summary.
        country: Two-letter code of the destination country.
        lock: Lock the candidate stock rows; needs an open transaction.

    Returns:
        A CartTotals whose total is the discounted subtotal plus the delivery price.
        The total is payable only when shipping.is_deliverable.
    """
    plan = get_allocation_plan(
        lines=[(priced.line.variant, priced.line.quantity) for priced in summary.lines],
        lock=lock,
    )
    shipping = (
        get_shipping_quote(plan=plan, country=country)
        if summary.delivery is None
        else get_agreed_quote(plan=plan, country=country, delivery=summary.delivery)
    )
    return CartTotals(
        plan=plan,
        shipping=shipping,
        total=summary.discounted_subtotal + shipping.price,
    )


def _unit_price(*, line: CartLine) -> Decimal:
    """Return the price agreed in a quote, else the variant's current one."""
    return line.variant.price if line.agreed_price is None else line.agreed_price


def _agreed_delivery(*, cart: Cart) -> AgreedDelivery | None:
    """Return the delivery agreed in the quote the cart belongs to, if it has one."""
    if cart.agreed_delivery_price is None:
        return None
    return AgreedDelivery(
        price=cart.agreed_delivery_price,
        cost_price=cart.agreed_delivery_cost or ZERO,
        min_delivery_days=cart.agreed_min_days or 0,
        max_delivery_days=cart.agreed_max_days or 0,
    )


def _cart_discount(*, cart: Cart, subtotal: Decimal, lock: bool) -> CartDiscount:
    """Validate the cart's code against its subtotal, capturing the broken rule."""
    try:
        discount = get_voucher_discount(
            code=cart.discount_code,
            subtotal=subtotal,
            user=cart.user,
            email=get_cart_email(cart=cart),
            lock=lock,
        )
    except BusinessError as error:
        return CartDiscount(code=cart.discount_code, error=error)
    return CartDiscount(
        code=discount.voucher.code, voucher=discount.voucher, amount=discount.amount
    )
