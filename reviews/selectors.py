from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Avg, Count, QuerySet
from django.utils import timezone

from catalog.models import Product
from orders.models import Fulfillment, Order, OrderEvent, OrderLine
from orders.selectors import WITHDRAWAL_MESSAGE
from reviews.exceptions import ReviewLinkInvalidError
from reviews.models import Review, ReviewInvite

REVIEWS_SHOWN = 6
INVITE_TTL = timedelta(days=90)
AUTHOR_NAME_LENGTH = 60


@dataclass(frozen=True, slots=True)
class ProductReviews:
    """Count, mean rating and latest published reviews of a product.

    stars is the mean rounded to whole stars.
    """

    count: int
    average: Decimal | None
    stars: int
    reviews: tuple[Review, ...]


@dataclass(frozen=True, slots=True)
class InviteLine:
    """A reviewable order line with its product and existing review, if any."""

    line: OrderLine
    product: Product
    review: Review | None


@dataclass(frozen=True, slots=True)
class InviteDetail:
    """A review invite with its order's reviewable lines and a default author name.

    is_open is whether the order still accepts reviews.
    """

    invite: ReviewInvite
    order: Order
    lines: tuple[InviteLine, ...]
    author_name: str
    is_open: bool


def get_product_reviews(
    *, product: Product, limit: int = REVIEWS_SHOWN
) -> ProductReviews:
    """Return the product's published reviews, newest first.

    Args:
        product: The product; reviews of all its variants are included.
        limit: Maximum number of reviews; count and average cover all of them.
    """
    published = Review.objects.filter(product=product, status=Review.Status.PUBLISHED)
    summary = published.aggregate(count=Count("pk"), average=Avg("rating"))
    if not summary["count"]:
        return ProductReviews(count=0, average=None, stars=0, reviews=())
    average = Decimal(str(summary["average"])).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )
    return ProductReviews(
        count=summary["count"],
        average=average,
        stars=int(average.quantize(Decimal(1), rounding=ROUND_HALF_UP)),
        reviews=tuple(
            published.select_related("order_line").order_by("-published_at", "-pk")[
                :limit
            ]
        ),
    )


def get_invite(*, token: str) -> ReviewInvite:
    """Return the review invite with the token, and its order with the address.

    Raises:
        ReviewLinkInvalidError: when the token is unknown or the invite is older than
            INVITE_TTL.
    """
    invite = (
        ReviewInvite.objects.select_related("order__shipping_address")
        .filter(token=token)
        .first()
    )
    if invite is None or invite.created_at < timezone.now() - INVITE_TTL:
        raise ReviewLinkInvalidError()
    return invite


def get_invite_detail(*, token: str) -> InviteDetail:
    """Return the review invite with the token and its order's reviewable lines.

    Raises:
        ReviewLinkInvalidError: as get_invite does.
    """
    invite = get_invite(token=token)
    order = invite.order
    lines = list_reviewable_lines(order=order)
    reviews = {
        review.order_line_id: review
        for review in Review.objects.filter(order_line__in=lines)
    }
    address = order.shipping_address
    author_name = ""
    if address is not None:
        initial = f" {address.last_name[:1]}." if address.last_name else ""
        author_name = f"{address.first_name}{initial}"[:AUTHOR_NAME_LENGTH]
    return InviteDetail(
        is_open=order_takes_reviews(order=order),
        invite=invite,
        order=order,
        lines=tuple(
            InviteLine(
                line=line, product=line.variant.product, review=reviews.get(line.pk)
            )
            for line in lines
            if line.variant is not None
        ),
        author_name=author_name,
    )


def order_takes_reviews(*, order: Order) -> bool:
    """Return whether the order is paid in full and nothing of it comes back.

    An order takes none once a parcel was returned or its buyer withdrew.
    """
    return (
        order.payment_status == Order.PaymentStatus.PAID
        and not Fulfillment.objects.filter(
            order=order, status=Fulfillment.Status.RETURNED
        ).exists()
        and not list_withdrawals().filter(order=order).exists()
    )


def list_withdrawals() -> QuerySet[OrderEvent]:
    """Return the notes of orders whose buyer withdrew from the contract online."""
    return OrderEvent.objects.filter(
        kind=OrderEvent.Kind.NOTE, message=WITHDRAWAL_MESSAGE
    )


def list_reviewable_lines(*, order: Order) -> list[OrderLine]:
    """Return the order's first line of each published product.

    Lines whose variant was deleted are excluded.
    """
    lines = (
        OrderLine.objects.filter(
            order=order,
            variant__isnull=False,
            variant__product__is_published=True,
        )
        .select_related("variant__product")
        .prefetch_related("variant__product__images")
        .order_by("pk")
    )
    seen = set()
    reviewable = []
    for line in lines:
        if line.variant is not None and line.variant.product_id not in seen:
            seen.add(line.variant.product_id)
            reviewable.append(line)
    return reviewable
