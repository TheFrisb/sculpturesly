from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from django.conf import settings
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from accounts.models import User
from cart.models import Cart
from cart.selectors import (
    CartSummary,
    CartSummaryLine,
    CartTotals,
    get_cart_summary,
    get_cart_totals,
)
from catalog.models import ProductVariant
from catalog.selectors import prefetch_materials
from common.countries import EU_COUNTRIES, country_name
from common.money import ZERO, quantize
from orders.models import Order
from quotes.models import Quote, QuoteLine
from shipping.selectors import (
    HANDLING_DAYS,
    DeliveryEstimate,
    DeliveryProblem,
    add_working_days,
    estimate_shipping,
)
from suppliers.selectors import get_available_quantities
from suppliers.services import PARCEL_MAX_WEIGHT_GRAMS

STORE_COUNTRY = "BG"


class QuoteState(StrEnum):
    """Where a quote stands for the buyer."""

    REQUESTED = "requested"
    PRICED = "priced"
    EXPIRED = "expired"
    REFUSED = "refused"
    CLOSED = "closed"
    PAYING = "paying"
    ORDERED = "ordered"


@dataclass(frozen=True, slots=True)
class CartOffer:
    """What a cart can do next: be ordered, be sent in for a delivery price, or both.

    summary holds the pieces that have a delivery price online, and its waiting those
    that have none. problem is why the pieces with a price cannot be ordered to the
    country together. delivery is their estimate and totals their price, both None when
    they are not known. country is "" when it is not known, or not one we deliver to.
    """

    summary: CartSummary
    country: str = ""
    problem: DeliveryProblem | None = None
    delivery: DeliveryEstimate | None = None
    totals: CartTotals | None = None

    @property
    def lines(self) -> list[CartSummaryLine]:
        """The pieces that can be bought, with a delivery price online or without."""
        return self.summary.lines + self.summary.waiting

    @property
    def quantity(self) -> int:
        """The number of units that can be bought."""
        return sum(priced.line.quantity for priced in self.lines)

    @property
    def cart_quantity(self) -> int:
        """The number of units in the cart, those sold out included."""
        sold_out = sum(priced.line.quantity for priced in self.summary.sold_out)
        return self.quantity + sold_out

    @property
    def subtotal(self) -> Decimal:
        """The price of the pieces that can be bought, without delivery."""
        return sum((priced.total for priced in self.lines), ZERO)

    @property
    def is_short(self) -> bool:
        """Whether stock covers some piece in part only."""
        return any(priced.shortage for priced in self.lines)

    @property
    def total(self) -> Decimal:
        """What the pieces with a price cost: with delivery once that is known."""
        if self.totals is not None and self.delivery is not None:
            return self.totals.total
        return self.summary.discounted_subtotal

    @property
    def place(self) -> str:
        """The name of the country, "" when it is not known."""
        return country_name(self.country) if self.country else ""

    @property
    def due(self) -> date:
        """The day by which a delivery price asked for today is promised."""
        return get_due_day()

    @property
    def can_order(self) -> bool:
        """Whether the checkout takes the pieces that have a price."""
        return bool(self.summary.lines) and self.problem is None

    @property
    def can_ask(self) -> bool:
        """Whether a delivery price can be asked for."""
        return bool(self.summary.waiting) or self.problem is not None


@dataclass(frozen=True, slots=True)
class QuotedLine:
    """A piece of a quote at the price agreed, or at the current one before that."""

    line: QuoteLine
    unit_price: Decimal
    total: Decimal
    available: int | None

    @property
    def is_short(self) -> bool:
        """Whether stock no longer covers the quantity."""
        return self.available is not None and self.available < self.line.quantity


@dataclass(frozen=True, slots=True)
class QuoteDetail:
    """Page data of a quote. order is the one being paid or paid, if there is one."""

    quote: Quote
    state: QuoteState
    lines: list[QuotedLine]
    left_out: list[QuotedLine] = field(default_factory=list)
    order: Order | None = None

    @property
    def subtotal(self) -> Decimal:
        """The price of the pieces, without delivery."""
        return sum((line.total for line in self.lines), ZERO)

    @property
    def total(self) -> Decimal:
        """The price of the pieces with the delivery, once it is known."""
        return self.subtotal + (self.quote.delivery_price or ZERO)

    @property
    def days(self) -> str:
        """The working days from payment to delivery, such as "5 to 8"."""
        if self.quote.min_days == self.quote.max_days:
            return str(self.quote.max_days)
        return f"{self.quote.min_days} to {self.quote.max_days}"

    @property
    def short_lines(self) -> list[QuotedLine]:
        """The pieces that sold since they were asked for."""
        return [line for line in self.lines if line.is_short]

    @property
    def is_heavy(self) -> bool:
        """Whether a piece is too heavy for a parcel."""
        return any(is_heavy(variant=line.line.variant) for line in self.lines)


def get_due_day() -> date:
    """Return the day by which a delivery price asked for today is promised.

    It is QUOTE_ANSWER_DAYS ahead, in the working days of STORE_COUNTRY.
    """
    return add_working_days(
        timezone.localdate(), settings.QUOTE_ANSWER_DAYS, country=STORE_COUNTRY
    )


def is_heavy(*, variant: ProductVariant) -> bool:
    """Return whether a variant is known to be too heavy for a parcel."""
    return (variant.weight_grams or 0) > PARCEL_MAX_WEIGHT_GRAMS


def get_cart_offer(
    *,
    cart: Cart | None,
    country: str,
    leaves_sold_out: bool = False,
    priced: Sequence[CartSummaryLine] | None = None,
) -> CartOffer:
    """Return which pieces of a cart can be ordered and which need a delivery price.

    Args:
        country: Two-letter code of the destination; "" when it is not known, which
            leaves problem and delivery empty. So does a country outside the EU without
            a rate, for which no price can be asked either.
        leaves_sold_out: Leave the pieces of which none can be bought out of the offer,
            as get_cart_summary does.
        priced: As for get_cart_summary.
    """
    summary = get_cart_summary(
        cart=cart, is_orderable=True, leaves_sold_out=leaves_sold_out, priced=priced
    )
    if not summary.lines or not country:
        return CartOffer(summary=summary, country=country)
    totals = get_cart_totals(summary=summary, country=country)
    problem = totals.shipping.problem
    if problem == DeliveryProblem.NO_RATE and country not in EU_COUNTRIES:
        return CartOffer(summary=summary)
    return CartOffer(
        summary=summary,
        country=country,
        problem=problem,
        delivery=estimate_shipping(quote=totals.shipping),
        totals=totals,
    )


def get_current_order(*, quote: Quote) -> Order | None:
    """Return the quote's order that waits for its payment or was paid."""
    return (
        quote.orders.exclude(
            status=Order.Status.CANCELED, payment_status=Order.PaymentStatus.UNPAID
        )
        .order_by("-pk")
        .first()
    )


def get_quote_state(*, quote: Quote, order: Order | None) -> QuoteState:
    """Return where the quote stands.

    Args:
        order: What get_current_order returns for it.
    """
    if order is not None:
        if order.payment_status == Order.PaymentStatus.UNPAID:
            return QuoteState.PAYING
        return QuoteState.ORDERED
    if (
        quote.status == Quote.Status.PRICED
        and quote.expires_on is not None
        and quote.expires_on < timezone.localdate()
    ):
        return QuoteState.EXPIRED
    return QuoteState(quote.status)


def get_quote_detail(*, quote: Quote) -> QuoteDetail:
    """Return the pieces of a quote with their prices, stock and state.

    Each line's variant, product, product type, images and materials are loaded.
    """
    order = get_current_order(quote=quote)
    rows = list(
        quote.lines.select_related("variant__product__product_type").prefetch_related(
            "variant__product__images", prefetch_materials("variant__product__")
        )
    )
    available = get_available_quantities(variants=[row.variant for row in rows])
    lines = []
    for row in rows:
        price = row.variant.price if row.unit_price is None else row.unit_price
        lines.append(
            QuotedLine(
                line=row,
                unit_price=price,
                total=quantize(price * row.quantity),
                available=(
                    available[row.variant_id] if row.variant.product.is_published else 0
                ),
            )
        )
    return QuoteDetail(
        quote=quote,
        state=get_quote_state(quote=quote, order=order),
        lines=[line for line in lines if not line.line.is_left_out],
        left_out=[line for line in lines if line.line.is_left_out],
        order=order,
    )


def get_transit_days(*, min_days: int, max_days: int) -> tuple[int, int]:
    """Return a carrier's days, given those from payment to delivery.

    The store counts HANDLING_DAYS before the carrier's days everywhere, so they are
    taken off here.
    """
    return (
        max(min_days - HANDLING_DAYS[0], 0),
        max(max_days - HANDLING_DAYS[1], 0),
    )


def list_visitor_quotes(
    *, user: User | None, tokens: Collection[str]
) -> QuerySet[Quote]:
    """Return the quotes of an account and those asked for in this browser.

    Those already paid are left out, as the order takes over from there.
    """
    own = Q(token__in=tokens)
    if user is not None:
        own |= Q(user=user)
    return Quote.objects.filter(own).exclude(
        Exists(
            Order.objects.filter(quote=OuterRef("pk")).exclude(
                payment_status=Order.PaymentStatus.UNPAID
            )
        )
    )


def list_open_quotes(*, user: User | None, tokens: Collection[str]) -> QuerySet[Quote]:
    """Return a visitor's quotes that wait for a price, or whose price still holds."""
    return list_visitor_quotes(user=user, tokens=tokens).filter(
        Q(status=Quote.Status.REQUESTED)
        | Q(status=Quote.Status.PRICED, expires_on__gte=timezone.localdate())
    )
