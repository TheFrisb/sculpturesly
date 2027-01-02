import logging
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import Address, User
from cart.exceptions import (
    CartGoneError,
    ProductUnavailableError,
    QuantityUnavailableError,
)
from cart.models import Cart, CartLine
from cart.selectors import CartSummaryLine, get_cart_summary
from cart.services import add_several_to_cart, delete_cart, set_checkout_details
from common.emails import normalize_email
from mailer.services import send_email
from notifications.services import notify_quote_requested
from orders.models import Order
from orders.services import place_order, withdraw_order
from quotes.exceptions import (
    DaysTooFewError,
    NoPieceLeftError,
    NothingToQuoteError,
    PriceIncompleteError,
    QuoteBeingPaidError,
    QuoteClosedError,
    QuoteExpiredError,
    ReturnCostRequiredError,
)
from quotes.models import Quote, QuoteLine
from quotes.selectors import (
    STORE_COUNTRY,
    QuoteDetail,
    QuoteState,
    get_current_order,
    get_due_day,
    get_quote_detail,
    get_quote_state,
    get_transit_days,
)
from shipping.selectors import (
    HANDLING_DAYS,
    add_working_days,
    get_shipping_quote,
    needs_delivery_quote,
)
from suppliers.selectors import get_allocation_plan

logger = logging.getLogger(__name__)

EMAILS = "quotes/emails"
FEWEST_MAX_DAYS = 2
OPEN_STATES = (QuoteState.REQUESTED, QuoteState.PRICED)
REPEATABLE_STATES = (QuoteState.EXPIRED, QuoteState.CLOSED)


def request_quote(
    *,
    cart: Cart,
    email: str,
    country: str,
    postal_code: str,
    is_whole_cart: bool = False,
    company: str = "",
    vat_number: str = "",
    note: str = "",
    user: User | None = None,
) -> Quote:
    """Move pieces from the cart into a request for a delivery price.

    The buyer gets an email with the link to the request, the store one with the
    link to it in the admin, and Discord a message.

    Args:
        cart: Saved cart.
        is_whole_cart: Ask for every piece, not only for those the checkout has no
            delivery price for.

    Raises:
        CartGoneError: when the cart was ordered or deleted meanwhile.
        NothingToQuoteError: when the cart holds no such piece.
        ProductUnavailableError: when a product is no longer published.
        QuantityUnavailableError: when a line exceeds stock; params carry available.
    """
    with transaction.atomic():
        if not Cart.objects.select_for_update().filter(pk=cart.pk).exists():
            raise CartGoneError()
        summary = get_cart_summary(
            cart=cart, is_orderable=not is_whole_cart, is_shown=False
        )
        asked = summary.lines if is_whole_cart else summary.waiting
        if not asked:
            raise NothingToQuoteError()
        for priced in asked:
            _check_available(priced=priced)
        quote = Quote.objects.create(
            user=user,
            email=normalize_email(email),
            country=country,
            postal_code=postal_code,
            company=company,
            vat_number=vat_number,
            note=note,
            due_on=get_due_day(),
        )
        QuoteLine.objects.bulk_create(
            QuoteLine(
                quote=quote,
                variant_id=priced.line.variant_id,
                quantity=priced.line.quantity,
            )
            for priced in asked
        )
        CartLine.objects.filter(pk__in=[priced.line.pk for priced in asked]).delete()
        _announce_request(quote=quote)
    logger.info("Quote %s requested for %s line(s)", quote.pk, len(asked))
    return quote


def correct_quote_email(*, quote: Quote, email: str) -> Quote:
    """Send the last email of an open quote again, to the address given now.

    Raises:
        QuoteClosedError: when the quote no longer waits for a price or an answer.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state not in OPEN_STATES:
            raise QuoteClosedError()
        quote.email = normalize_email(email)
        quote.save(update_fields=["email", "last_updated_at"])
        template = (
            "request_received" if state == QuoteState.REQUESTED else "quote_ready"
        )
        _email_buyer(quote=quote, template=template)
    logger.info("Quote %s goes to another address", quote.pk)
    return quote


def close_quote(*, quote: Quote) -> Quote:
    """Close an open quote because the buyer does not want it.

    Raises:
        QuoteClosedError: when the quote is not open, or is being paid.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state not in OPEN_STATES:
            raise QuoteClosedError()
        _end_quote(quote=quote, status=Quote.Status.CLOSED)
    logger.info("Quote %s closed by the buyer", quote.pk)
    return quote


def repeat_quote(*, quote: Quote) -> Quote:
    """Open a closed quote again, or ask for a new price for the same pieces.

    A closed quote whose price still holds is as it was; any other becomes a new
    request under the same link.

    Raises:
        QuoteClosedError: when the quote is open, refused or ordered.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state not in REPEATABLE_STATES:
            raise QuoteClosedError()
        quote.ended_at = None
        if (
            state == QuoteState.CLOSED
            and quote.expires_on is not None
            and quote.expires_on >= timezone.localdate()
        ):
            quote.status = Quote.Status.PRICED
            quote.save(update_fields=["status", "ended_at", "last_updated_at"])
            return quote
        _drop_cart(quote=quote)
        quote.status = Quote.Status.REQUESTED
        quote.due_on = get_due_day()
        quote.delay_count = 0
        quote.store_reminded_at = quote.buyer_reminded_at = None
        quote.delivery_price = quote.delivery_cost = quote.return_cost = None
        quote.min_days = quote.max_days = quote.expires_on = None
        quote.message = ""
        quote.save()
        quote.lines.update(unit_price=None, is_left_out=False)
        _announce_request(quote=quote)
    logger.info("Quote %s requested again", quote.pk)
    return quote


def take_pieces_back(*, quote: Quote, cart: Cart) -> Quote:
    """Put the pieces of a quote into a cart and close the quote.

    A piece that sold out or left the store meanwhile is skipped.

    Raises:
        QuoteBeingPaidError: when an order of the quote waits for its payment or is
            paid.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state in (QuoteState.PAYING, QuoteState.ORDERED):
            raise QuoteBeingPaidError()
        lines = list(quote.lines.select_related("variant__product__product_type"))
        refusals = add_several_to_cart(
            cart=cart, pieces=[(line.variant, line.quantity) for line in lines]
        )
        for line, refusal in zip(lines, refusals, strict=True):
            if refusal is not None:
                logger.info("Quote line %s stays out of the cart: %s", line.pk, refusal)
        if state in OPEN_STATES:
            _end_quote(quote=quote, status=Quote.Status.CLOSED)
    logger.info("Quote %s given back as cart %s", quote.pk, cart.pk)
    return quote


def send_price(
    *,
    quote: Quote,
    delivery_price: Decimal | None = None,
    delivery_cost: Decimal | None = None,
    min_days: int | None = None,
    max_days: int | None = None,
    return_cost: Decimal | None = None,
    message: str = "",
) -> Quote:
    """Answer a request with a delivery price, and fix every price for some days.

    Without a delivery price, that of a parcel is used when parcels can carry the
    pieces, now that their weights are on file.

    Args:
        quote: Its lines say which pieces are left out.
        min_days: Fewest working days from payment to delivery.
        max_days: Most working days from payment to delivery.
        return_cost: What sending the pieces back costs the buyer.
        message: Shown to the buyer with the price.

    Raises:
        QuoteClosedError: when the quote does not wait for a price.
        NoPieceLeftError: when every piece is left out.
        PriceIncompleteError: when a figure is missing and no parcel price replaces
            it.
        DaysTooFewError: when the days are out of order or too few.
        ReturnCostRequiredError: when a piece is too heavy for a parcel and
            return_cost is not given.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state not in (*OPEN_STATES, QuoteState.EXPIRED):
            raise QuoteClosedError()
        detail = get_quote_detail(quote=quote)
        if not detail.lines:
            raise NoPieceLeftError()
        terms = (delivery_price, delivery_cost, min_days, max_days)
        if all(term is None for term in terms):
            terms = _parcel_terms(quote=quote, detail=detail)
        price, cost, fewest, most = terms
        if price is None or cost is None or fewest is None or most is None:
            raise PriceIncompleteError()
        if most < FEWEST_MAX_DAYS or not 1 <= fewest <= most:
            raise DaysTooFewError()
        if detail.is_heavy and return_cost is None:
            raise ReturnCostRequiredError()
        _drop_cart(quote=quote)
        quote.status = Quote.Status.PRICED
        quote.delivery_price = price
        quote.delivery_cost = cost
        quote.min_days = fewest
        quote.max_days = most
        quote.return_cost = return_cost
        quote.message = message
        quote.expires_on = timezone.localdate() + timedelta(
            days=settings.QUOTE_VALID_DAYS
        )
        quote.buyer_reminded_at = quote.ended_at = None
        quote.save()
        for priced in [*detail.lines, *detail.left_out]:
            QuoteLine.objects.filter(pk=priced.line.pk).update(
                unit_price=priced.line.variant.price
            )
        _email_buyer(quote=quote, template="quote_ready")
    logger.info("Quote %s priced, open until %s", quote.pk, quote.expires_on)
    return quote


def refuse_quote(*, quote: Quote, message: str = "") -> Quote:
    """Answer a request with the news that the pieces cannot be delivered.

    Raises:
        QuoteClosedError: when the quote does not wait for a price.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state != QuoteState.REQUESTED:
            raise QuoteClosedError()
        quote.message = message
        quote.save(update_fields=["message", "last_updated_at"])
        _end_quote(quote=quote, status=Quote.Status.REFUSED)
        _email_buyer(quote=quote, template="quote_refused")
    logger.info("Quote %s refused", quote.pk)
    return quote


def open_quote_cart(*, quote: Quote) -> Cart:
    """Return the cart that holds the quote's pieces at its prices.

    It belongs to no account and to no session, so it never mixes with the visitor's
    own cart. It is made again when it was ordered or swept.

    Raises:
        QuoteBeingPaidError: when an order of the quote waits for its payment or is
            paid.
        QuoteExpiredError: when the last day has passed.
        QuoteClosedError: when the quote has no price.
    """
    with transaction.atomic():
        quote, state = _lock_quote(quote_id=quote.pk)
        if state in (QuoteState.PAYING, QuoteState.ORDERED):
            raise QuoteBeingPaidError()
        if state == QuoteState.EXPIRED:
            raise QuoteExpiredError()
        if state != QuoteState.PRICED:
            raise QuoteClosedError()
        if quote.cart is not None:
            return quote.cart
        fewest, most = get_transit_days(
            min_days=quote.min_days or 0, max_days=quote.max_days or 0
        )
        cart = Cart.objects.create(
            agreed_delivery_price=quote.delivery_price,
            agreed_delivery_cost=quote.delivery_cost,
            agreed_min_days=fewest,
            agreed_max_days=most,
        )
        CartLine.objects.bulk_create(
            CartLine(
                cart=cart,
                variant_id=line.variant_id,
                quantity=line.quantity,
                agreed_price=line.unit_price,
            )
            for line in quote.lines.filter(is_left_out=False)
        )
        quote.cart = cart
        quote.save(update_fields=["cart", "last_updated_at"])
    return cart


def order_quote(
    *,
    quote: Quote,
    email: str,
    shipping_address: Address,
    billing_address: Address | None = None,
    customer_note: str = "",
    user: User | None = None,
) -> Order:
    """Place the order of a quote at its prices.

    Nothing of what the buyer typed stays with the quote when the order is refused,
    because other people may have its link.

    Args:
        user: Account that gets the order; None for a guest.

    Raises:
        BusinessError: as open_quote_cart and place_order do.
    """
    with transaction.atomic():
        cart = open_quote_cart(quote=quote)
        set_checkout_details(
            cart=cart,
            email=email,
            shipping_address=shipping_address,
            billing_address=billing_address,
            customer_note=customer_note,
        )
        order = place_order(cart=cart, user=user)
        order.quote = quote
        order.save(update_fields=["quote", "last_updated_at"])
    logger.info("Quote %s ordered as %s", quote.pk, order.pk)
    return order


def release_quote_order(*, order: Order) -> Quote | None:
    """Cancel an unpaid order of a quote, so that the quote can be accepted again.

    Returns:
        The quote, or None when it was deleted meanwhile.

    Raises:
        OrderPaidError: when the order is no longer unpaid; params carry order.
    """
    return withdraw_order(order=order).quote


def tell_quote_paid(*, order: Order) -> None:
    """Email the person who asked for the quote when someone else paid for it."""
    quote = order.quote
    if quote is None or quote.email == order.email:
        return
    _email_buyer(quote=quote, template="quote_paid")


def follow_up_requests() -> None:
    """Remind the store of due requests, and give buyers a new day for late ones.

    The store is reminded one working day ahead. A buyer hears of a delay at most
    QUOTE_MAX_DELAYS times; after that an error is logged on every run until a person
    answers the request.
    """
    today = timezone.localdate()
    waiting = Quote.objects.filter(status=Quote.Status.REQUESTED)
    for quote in waiting.filter(due_on__lt=today):
        try:
            _delay_quote(quote=quote)
        except Exception:
            logger.exception("Delay of quote %s was not handled", quote.pk)
    for quote in waiting.filter(
        due_on__lte=add_working_days(today, 1, country=STORE_COUNTRY),
        store_reminded_at=None,
    ):
        with transaction.atomic():
            quote.store_reminded_at = timezone.now()
            quote.save(update_fields=["store_reminded_at", "last_updated_at"])
            _email_store(quote=quote, template="price_due")


def remind_buyers() -> int:
    """Remind buyers once, QUOTE_REMINDER_DAYS before the last day of their quote.

    Returns:
        The number of reminders sent.
    """
    today = timezone.localdate()
    count = 0
    for quote in Quote.objects.filter(
        status=Quote.Status.PRICED,
        buyer_reminded_at=None,
        expires_on__gte=today,
        expires_on__lte=today + timedelta(days=settings.QUOTE_REMINDER_DAYS),
    ):
        if get_current_order(quote=quote) is not None:
            continue
        with transaction.atomic():
            quote.buyer_reminded_at = timezone.now()
            quote.save(update_fields=["buyer_reminded_at", "last_updated_at"])
            _email_buyer(quote=quote, template="quote_reminder")
        count += 1
    return count


def delete_ended_quotes() -> int:
    """Delete quotes QUOTE_RETENTION_DAYS after they ended or their last day passed.

    An order made from one stays.

    Returns:
        The number of quotes deleted.
    """
    now = timezone.now()
    kept = timedelta(days=settings.QUOTE_RETENTION_DAYS)
    ended = list(
        Quote.objects.filter(ended_at__lt=now - kept).union(
            Quote.objects.filter(
                status=Quote.Status.PRICED,
                expires_on__lt=timezone.localdate() - kept,
            )
        )
    )
    for quote in ended:
        with transaction.atomic():
            _drop_cart(quote=quote)
            quote.delete()
    if ended:
        logger.info("Deleted %s ended quote(s)", len(ended))
    return len(ended)


def _delay_quote(*, quote: Quote) -> None:
    """Promise a late request a new day, or log it once the promises are used up."""
    if quote.delay_count >= settings.QUOTE_MAX_DELAYS:
        logger.error(
            "Quote %s has waited for a price since %s", quote.pk, quote.created_at
        )
        return
    with transaction.atomic():
        quote.delay_count += 1
        quote.due_on = get_due_day()
        quote.store_reminded_at = None
        quote.save(
            update_fields=[
                "delay_count",
                "due_on",
                "store_reminded_at",
                "last_updated_at",
            ]
        )
        context = _context(quote=quote)
        _email_buyer(quote=quote, template="quote_delayed", context=context)
        _email_store(quote=quote, template="price_due", context=context)
    logger.info("Quote %s delayed to %s", quote.pk, quote.due_on)


def _lock_quote(*, quote_id: int) -> tuple[Quote, QuoteState]:
    """Return the quote re-fetched and row-locked, with its state."""
    quote = Quote.objects.select_for_update().get(pk=quote_id)
    order = get_current_order(quote=quote)
    return quote, get_quote_state(quote=quote, order=order)


def _end_quote(*, quote: Quote, status: Quote.Status) -> None:
    """Close the locked quote with the status given."""
    _drop_cart(quote=quote)
    quote.status = status
    quote.ended_at = timezone.now()
    quote.save(update_fields=["status", "ended_at", "last_updated_at"])


def _drop_cart(*, quote: Quote) -> None:
    """Delete the cart made for the quote, whose prices no longer hold."""
    cart = quote.cart
    if cart is None:
        return
    quote.cart = None
    quote.save(update_fields=["cart", "last_updated_at"])
    delete_cart(cart=cart)


def _check_available(*, priced: CartSummaryLine) -> None:
    variant = priced.line.variant
    if not variant.product.is_published:
        raise ProductUnavailableError(variant=variant)
    if priced.shortage:
        raise QuantityUnavailableError(available=priced.available, variant=variant)


def _parcel_terms(
    *, quote: Quote, detail: QuoteDetail
) -> tuple[Decimal | None, Decimal | None, int | None, int | None]:
    """Return price, cost and days when parcels can carry the pieces, else nothing."""
    variants = [(line.line.variant, line.line.quantity) for line in detail.lines]
    if any(needs_delivery_quote(variant=variant) for variant, _ in variants):
        return None, None, None, None
    shipping = get_shipping_quote(
        plan=get_allocation_plan(lines=variants), country=quote.country
    )
    if not shipping.shipments or not shipping.is_deliverable:
        return None, None, None, None
    cost = sum(
        (part.option.cost_price for part in shipping.shipments if part.option),
        Decimal(0),
    )
    return (
        shipping.price,
        cost,
        HANDLING_DAYS[0] + (shipping.min_delivery_days or 0),
        HANDLING_DAYS[1] + (shipping.max_delivery_days or 0),
    )


def _announce_request(*, quote: Quote) -> None:
    """Tell the buyer, the store and Discord that a delivery price was asked for."""
    context = _context(quote=quote)
    _email_buyer(quote=quote, template="request_received", context=context)
    _email_store(quote=quote, template="new_request", context=context)
    notify_quote_requested(quote=quote)


def _email_buyer(
    *, quote: Quote, template: str, context: dict[str, Any] | None = None
) -> None:
    """Email the buyer.

    Args:
        context: What _context returned for the quote, when two emails share it.
    """
    send_email(
        to=quote.email,
        template=f"{EMAILS}/{template}",
        context=context or _context(quote=quote),
    )


def _email_store(
    *, quote: Quote, template: str, context: dict[str, Any] | None = None
) -> None:
    """Email the store at NEW_ORDER_EMAIL, or at its inbox while that is empty.

    Args:
        context: As for _email_buyer.
    """
    send_email(
        to=settings.NEW_ORDER_EMAIL or settings.STORE_INBOX_EMAIL,
        template=f"{EMAILS}/{template}",
        context=context or _context(quote=quote),
    )


def _context(*, quote: Quote) -> dict[str, Any]:
    return {"quote": quote, "detail": get_quote_detail(quote=quote)}
