import logging
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Max
from django.db.models.functions import Lower
from django.utils import timezone

from mailer.services import send_email
from notifications.services import notify_review_submitted
from orders.models import Fulfillment, Order
from reviews.exceptions import ReviewExistsError, ReviewNotAllowedError
from reviews.models import Review, ReviewInvite, ReviewOptOut
from reviews.selectors import list_reviewable_lines

logger = logging.getLogger(__name__)

INVITE_DELAY = timedelta(days=7)
INVITE_WINDOW = timedelta(days=30)


def send_due_review_invites() -> int:
    """Invite the buyers of orders shipped a week ago to review their pieces.

    An order is due once it is paid in full, all its pieces have shipped, and
    the last parcel left between INVITE_DELAY and INVITE_WINDOW ago, so an order
    from before reviews existed is never asked. Orders with a returned parcel,
    an invite already, or an address that asked not to be invited are skipped.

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
        .annotate(last_shipped=Max("fulfillments__shipped_at"))
        .filter(
            last_shipped__lte=now - INVITE_DELAY,
            last_shipped__gte=now - INVITE_WINDOW,
        )
        .annotate(email_key=Lower("email"))
        .exclude(email_key__in=ReviewOptOut.objects.values("email"))
    )
    return sum(send_review_invite(order=order) is not None for order in due)


def send_review_invite(*, order: Order) -> ReviewInvite | None:
    """Email the order's buyer a link to review the order's pieces, once.

    Args:
        order: A paid order whose pieces arrived; row-locked inside the call.

    Returns:
        The invite, or None when the order already has one or none of its
        pieces is still on sale.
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
    """Store a buyer's review of one piece of their order, pending moderation.

    Args:
        invite: The invite whose link the buyer opened.
        order_line_id: The order line the review is about.
        rating: Whole stars from 1 to 5.
        title: Optional headline.
        body: Optional text.
        author_name: Name shown with the review.

    Returns:
        The new review, pending.

    Raises:
        ReviewNotAllowedError: when the line is not one of the invite's order's
            reviewable lines, the order is no longer paid in full, or a parcel of
            it came back.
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
        if (
            line is None
            or line.variant is None
            or order.payment_status != Order.PaymentStatus.PAID
            or Fulfillment.objects.filter(
                order=order, status=Fulfillment.Status.RETURNED
            ).exists()
        ):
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
    """Show a review on its product's page.

    Args:
        review: The review; keeps its first publication date if it had one.
    """
    review.status = Review.Status.PUBLISHED
    review.published_at = review.published_at or timezone.now()
    review.save(update_fields=["status", "published_at", "last_updated_at"])
    logger.info("Review %s published", review.pk)
    return review


def reject_review(*, review: Review) -> Review:
    """Keep a review off its product's page.

    Args:
        review: The review, pending or published.
    """
    review.status = Review.Status.REJECTED
    review.published_at = None
    review.save(update_fields=["status", "published_at", "last_updated_at"])
    logger.info("Review %s rejected", review.pk)
    return review


def opt_out_of_review_invites(*, email: str) -> ReviewOptOut:
    """Never invite this address to review an order again.

    Args:
        email: The buyer's address; case and surrounding spaces do not matter.
    """
    opt_out, created = ReviewOptOut.objects.get_or_create(email=email.strip().lower())
    if created:
        logger.info("Review invites opted out as %s", opt_out.pk)
    return opt_out
