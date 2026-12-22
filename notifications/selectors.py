from django.db.models import Exists, OuterRef, Q

from orders.models import Order
from payments.models import Payment

PAID_BEFORE = Exists(
    Payment.objects.filter(
        order=OuterRef("order"),
        status__in=(
            Payment.Status.PAID,
            Payment.Status.PARTIALLY_REFUNDED,
            Payment.Status.REFUNDED,
        ),
        completed_at__lt=OuterRef("completed_at"),
    )
)
NEEDS_REFUND = (
    Q(status=Payment.Status.PAID, order__status=Order.Status.CANCELED)
    | Q(status=Payment.Status.PARTIALLY_PAID)
    | Q(
        status=Payment.Status.PARTIALLY_REFUNDED,
        order__payment_status=Order.PaymentStatus.UNPAID,
    )
    | Q(PAID_BEFORE, status=Payment.Status.PAID)
)
