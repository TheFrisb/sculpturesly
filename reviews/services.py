import logging
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from common.emails import normalize_email
from mailer.services import send_email
from notifications.services import notify_review_submitted
from orders.models import Fulfillment, Order
from reviews.exceptions import ReviewExistsError, ReviewNotAllowedError
from reviews.models import Review, ReviewInvite, ReviewOptOut
from reviews.selectors import (
    list_reviewable_lines,
    list_withdrawals,
    order_takes_reviews,
)

logger = logging.getLogger(__name__)

INVITE_DELAY = timedelta(days=14)
INVITE_WINDOW = timedelta(days=30)


def send_due_review_invites() -> int:
    """Send review invites for recently shipped orders.

    An order is due when it is fulfilled, paid in full and last shipped between
    INVITE_WINDOW and INVITE_DELAY ago. Orders with a returned parcel, a
    withdrawal, an existing invite or an opted-out address are skipped.

    Returns:
        The number of invites sent.
    """
    now = timezone.now()
    due = (
        Order.objects.filter(
            status=Order.Status.FULFILLED,
            payment_status=Order.PaymentStatus.PAID,
            review_invite__isnull=True,
        )
        .exclude(fulfillments__status=Fulfillment.Status.RETURNED)
        .exclude(pk__in=list_withdrawals().values("order"))
        .annotate(last_shipped=Max("fulfillments__shipped_at"))
        .filter(
            last_shipped__lte=now - INVITE_DELAY,
            last_shipped__gte=now - INVITE_WINDOW,
        )
        .exclude(email__in=ReviewOptOut.objects.values("email"))
    )
    sent = 0
    for order in due:
        try:
            sent += send_review_invite(order=order) is not None
        except Exception:
            logger.exception("Could not send the review invite of order %s", order.pk)
    return sent


def send_review_invite(*, order: Order) -> ReviewInvite | None:
    """Create the order's review invite and queue its email, at most once per order.

    Args:
        order: A paid, shipped order; row-locked inside the call. Neither the state
            nor the opt-out is checked.

    Returns:
        The invite, or None when the order already has one or has no reviewable line.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if ReviewInvite.objects.filter(order=order).exists():
            return None
        lines = list_reviewable_lines(order=order)
        if not lines:
            return None
        invite = ReviewInvite.objects.create(
            order=order, token=secrets.token_urlsafe(32)
        )
        send_email(
            to=order.email,
            template="reviews/emails/review_invite",
            context={"invite": invite, "order": order, "lines": lines},
        )
    logger.info("Review invite %s sent for order %s", invite.pk, order.pk)
    return invite


def submit_review(
    *,
    invite: ReviewInvite,
    order_line_id: int,
    rating: int,
    title: str,
    body: str,
    author_name: str,
) -> Review:
    """Create a review of an order line, pending moderation.

    Locks the order row, so concurrent submissions cannot review a product twice.

    Args:
        invite: Invite whose order contains the line.
        order_line_id: Reviewed line, one of list_reviewable_lines.
        rating: Whole stars from 1 to 5.
        title: Headline; may be empty.
        body: Text; may be empty.
        author_name: Name shown with the review.

    Raises:
        ReviewNotAllowedError: when the line is not a reviewable line of the order,
            or the order is not paid in full or has a returned parcel.
        ReviewExistsError: when the order already has a review of that product.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=invite.order_id)
        line = next(
            (
                line
                for line in list_reviewable_lines(order=order)
                if line.pk == order_line_id
            ),
            None,
        )
        if line is None or line.variant is None or not order_takes_reviews(order=order):
            raise ReviewNotAllowedError()
        if Review.objects.filter(
            order_line__order=order, product_id=line.variant.product_id
        ).exists():
            raise ReviewExistsError()
        review = Review.objects.create(
            product_id=line.variant.product_id,
            order_line=line,
            rating=rating,
            title=title.strip(),
            body=body.strip(),
            author_name=author_name.strip(),
        )
        notify_review_submitted(review=review)
    logger.info("Review %s submitted for product %s", review.pk, review.product_id)
    return review


def publish_review(*, review: Review) -> Review:
    """Publish a review, keeping published_at if it is already set."""
    review.status = Review.Status.PUBLISHED
    review.published_at = review.published_at or timezone.now()
    review.save(update_fields=["status", "published_at", "last_updated_at"])
    logger.info("Review %s published", review.pk)
    return review


def reject_review(*, review: Review) -> Review:
    """Reject a pending or published review and clear published_at."""
    review.status = Review.Status.REJECTED
    review.published_at = None
    review.save(update_fields=["status", "published_at", "last_updated_at"])
    logger.info("Review %s rejected", review.pk)
    return review


def opt_out_of_review_invites(*, email: str) -> ReviewOptOut:
    """Exclude an address from future review invites. Idempotent.

    Args:
        email: Address to exclude; normalized before use.
    """
    opt_out, created = ReviewOptOut.objects.get_or_create(email=normalize_email(email))
    if created:
        logger.info("Review invites opted out as %s", opt_out.pk)
    return opt_out
