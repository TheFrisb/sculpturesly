from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from accounts.models import User
from common.emails import normalize_email
from common.money import format_money, quantize
from discounts.exceptions import (
    VoucherExpiredError,
    VoucherMinimumError,
    VoucherNotFoundError,
    VoucherNotYoursError,
    VoucherUsedUpError,
)
from discounts.models import Voucher, VoucherUse


@dataclass(frozen=True, slots=True)
class VoucherDiscount:
    """A voucher that holds for an order and what it takes off the pieces."""

    voucher: Voucher
    amount: Decimal


def get_voucher_discount(
    *,
    code: str,
    subtotal: Decimal,
    user: User | None = None,
    email: str = "",
    lock: bool = False,
) -> VoucherDiscount:
    """Check a voucher code against its rules and work out its discount.

    Args:
        code: Code the customer typed; case and surrounding spaces do not matter.
        subtotal: VAT-inclusive price of the pieces.
        user: Signed-in customer, whose own uses count toward the per-customer
            limit.
        email: Customer's email; uses on orders placed with it count too. Empty
            while it is not known.
        lock: Lock the voucher row, so its uses are counted and recorded one order
            at a time; needs an open transaction.

    Returns:
        The voucher and the amount it takes off: a percentage of the subtotal
        rounded half-up, or its fixed value capped at the subtotal.

    Raises:
        VoucherNotFoundError: when no active voucher has the code, or it has not
            started yet.
        VoucherExpiredError: when the voucher's end has passed.
        VoucherNotYoursError: when the voucher was made for another address
            than email; checked once email is known.
        VoucherMinimumError: when the subtotal is below the voucher's minimum;
            params carry minimum.
        VoucherUsedUpError: when the voucher reached its usage limit, overall or
            for this customer.
    """
    vouchers = Voucher.objects.alias(code_lower=Lower("code")).filter(
        code_lower=code.strip().lower(), is_active=True
    )
    if lock:
        vouchers = vouchers.select_for_update()
    voucher = vouchers.first()
    now = timezone.now()
    if voucher is None or (voucher.starts_at and voucher.starts_at > now):
        raise VoucherNotFoundError()
    if voucher.ends_at and voucher.ends_at <= now:
        raise VoucherExpiredError()
    if (
        voucher.email
        and email
        and normalize_email(email) != normalize_email(voucher.email)
    ):
        raise VoucherNotYoursError()
    if subtotal < voucher.min_subtotal:
        raise VoucherMinimumError(minimum=format_money(voucher.min_subtotal))
    if _is_used_up(voucher=voucher, user=user, email=email):
        raise VoucherUsedUpError()
    if voucher.kind == Voucher.Kind.PERCENT:
        amount = quantize(subtotal * voucher.value / 100)
    else:
        amount = min(voucher.value, subtotal)
    return VoucherDiscount(voucher=voucher, amount=amount)


def _is_used_up(*, voucher: Voucher, user: User | None, email: str) -> bool:
    """Whether the voucher reached its usage limit, overall or for the customer."""
    uses = VoucherUse.objects.filter(voucher=voucher)
    if voucher.usage_limit is not None and uses.count() >= voucher.usage_limit:
        return True
    if voucher.usage_limit_per_user is None:
        return False
    customer = Q(order__email=normalize_email(email))
    if user is not None:
        customer |= Q(user=user)
    return uses.filter(customer).count() >= voucher.usage_limit_per_user
