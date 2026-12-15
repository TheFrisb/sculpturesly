import logging
from collections import Counter
from collections.abc import Iterable
from contextlib import suppress
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from accounts.models import Address
from cart.exceptions import (
    CartGoneError,
    InvalidQuantityError,
    ProductUnavailableError,
    QuantityUnavailableError,
)
from cart.models import Cart, CartLine
from cart.selectors import get_cart_summary
from catalog.models import ProductVariant
from discounts.selectors import get_voucher_discount
from suppliers.selectors import get_available_quantities

logger = logging.getLogger(__name__)


def add_to_cart(*, cart: Cart, variant: ProductVariant, quantity: int = 1) -> CartLine:
    """Add quantity units of the variant to the cart, on top of any existing line.

    Args:
        cart: Saved cart to add to.
        variant: Variant to add; load product__product_type to save two queries.
        quantity: Units to add.

    Returns:
        The created or updated line, holding the summed quantity.

    Raises:
        InvalidQuantityError: when quantity is below 1.
        ProductUnavailableError: when the product is not published.
        QuantityUnavailableError: when the summed quantity exceeds stock;
            params carry available.
    """
    _check_quantity(quantity=quantity, minimum=1)
    with transaction.atomic():
        _lock_cart(cart_id=cart.pk)
        current = (
            CartLine.objects.filter(cart=cart, variant=variant)
            .values_list("quantity", flat=True)
            .first()
        )
        return _set_line(
            cart_id=cart.pk, variant=variant, quantity=(current or 0) + quantity
        )


def set_cart_line_quantity(*, line: CartLine, quantity: int) -> CartLine | None:
    """Set the line to an absolute quantity; 0 removes it.

    Args:
        line: Line to change.
        quantity: New quantity.

    Returns:
        The updated line, or None when it was removed.

    Raises:
        InvalidQuantityError: when quantity is negative.
        ProductUnavailableError: when the product is not published.
        QuantityUnavailableError: when quantity exceeds stock; params
            carry available.
    """
    _check_quantity(quantity=quantity, minimum=0)
    with transaction.atomic():
        _lock_cart(cart_id=line.cart_id)
        if quantity == 0:
            line.delete()
            return None
        return _set_line(cart_id=line.cart_id, variant=line.variant, quantity=quantity)


def merge_carts(*, source: Cart, target: Cart, keep_addresses: bool = False) -> Cart:
    """Fold the source cart's lines into the target and delete the source.

    An ownerless address the source held goes, unless the target keeps it or an
    order uses it.

    Args:
        source: Cart to empty and delete; its customer note, the one typed last,
            wins when set.
        target: Cart that keeps the lines; its email and discount code win when set.
        keep_addresses: The target takes the source's addresses when it has none,
            as when the source is the visitor's own reopened order; never on
            sign-in, where the source may be another person's guest cart.

    Returns:
        The target, with quantities of shared variants summed, each capped at the
        available stock; unpublished and out-of-stock variants are dropped.
    """
    if source.pk == target.pk:
        return target
    with transaction.atomic():
        for cart_id in sorted((source.pk, target.pk)):
            _lock_cart(cart_id=cart_id)
        lines = list(
            CartLine.objects.filter(cart_id__in=(source.pk, target.pk)).select_related(
                "variant__product__product_type"
            )
        )
        variants = {line.variant_id: line.variant for line in lines}
        quantities = Counter()
        for line in lines:
            quantities[line.variant_id] += line.quantity
        available = get_available_quantities(variants=variants.values())
        merged = []
        for variant_id, quantity in quantities.items():
            variant = variants[variant_id]
            limit = available[variant_id]
            if not variant.product.is_published:
                continue
            if limit is not None:
                quantity = min(quantity, limit)
            if quantity:
                merged.append(CartLine(cart=target, variant=variant, quantity=quantity))
        CartLine.objects.filter(cart=target).delete()
        source.delete()
        CartLine.objects.bulk_create(merged)
        target.email = target.email or source.email
        target.discount_code = target.discount_code or source.discount_code
        target.customer_note = source.customer_note or target.customer_note
        if keep_addresses and not (
            target.shipping_address_id or target.billing_address_id
        ):
            target.shipping_address_id = source.shipping_address_id
            target.billing_address_id = source.billing_address_id
        target.save(
            update_fields=[
                "email",
                "discount_code",
                "customer_note",
                "shipping_address",
                "billing_address",
                "last_updated_at",
            ]
        )
        kept = {target.shipping_address_id, target.billing_address_id}
        left = {source.shipping_address_id, source.billing_address_id} - kept
        _delete_guest_addresses(address_ids=left)
    return target


def set_checkout_details(
    *,
    cart: Cart,
    email: str,
    shipping_address: Address | None,
    billing_address: Address | None = None,
    customer_note: str = "",
) -> Cart:
    """Store the contact email, addresses and note of a checkout on the cart.

    Args:
        cart: Saved cart being checked out.
        email: Address the order confirmation goes to.
        shipping_address: Delivery address; an unsaved one is saved without an
            owner. None when nothing in the cart ships.
        billing_address: Billing address, treated the same way; None when it is
            the delivery address.
        customer_note: Note the customer left for the store; empty for none.

    Returns:
        The cart with its email, both addresses and its note set.

    Raises:
        CartGoneError: when the cart no longer exists, as after a second post
            of a checkout whose first one placed the order.
    """
    with transaction.atomic():
        _lock_cart(cart_id=cart.pk)
        try:
            cart.refresh_from_db(fields=["shipping_address", "billing_address"])
        except Cart.DoesNotExist:
            raise CartGoneError() from None
        replaced = {cart.shipping_address_id, cart.billing_address_id}
        for address in (shipping_address, billing_address):
            if address is not None and address.pk is None:
                address.save()
        cart.email = email
        cart.shipping_address = shipping_address
        cart.billing_address = billing_address
        cart.customer_note = customer_note
        cart.save(
            update_fields=[
                "email",
                "shipping_address",
                "billing_address",
                "customer_note",
                "last_updated_at",
            ]
        )
        kept = {cart.shipping_address_id, cart.billing_address_id}
        _delete_guest_addresses(address_ids=replaced - kept)
    return cart


def set_discount_code(*, cart: Cart, code: str) -> Cart:
    """Apply a discount code to the cart, or take its code off with an empty one.

    Only a code that holds for the cart's pieces is stored; it is checked again whenever
    the cart is priced, and by place_order with its voucher locked.

    Args:
        cart: Saved cart being checked out.
        code: Code the customer typed; case and surrounding spaces do not matter.

    Returns:
        The cart holding the voucher's code as written in the admin, or no code.

    Raises:
        VoucherNotFoundError: when no active voucher has the code, or it has not
            started yet.
        VoucherExpiredError: when the voucher's end has passed.
        VoucherMinimumError: when the pieces cost less than the voucher's minimum;
            params carry minimum.
        VoucherUsedUpError: when the voucher reached its usage limit, overall or
            for this customer.
    """
    code = code.strip()
    if code:
        user = cart.user
        discount = get_voucher_discount(
            code=code,
            subtotal=get_cart_summary(cart=cart).subtotal,
            user=user,
            email=cart.email or (user.email if user else ""),
        )
        code = discount.voucher.code
    Cart.objects.filter(pk=cart.pk).update(
        discount_code=code, last_updated_at=timezone.now()
    )
    cart.discount_code = code
    return cart


def delete_stale_guest_carts() -> int:
    """Delete guest carts untouched for GUEST_CART_RETENTION_DAYS, with their addresses.

    Such a cart outlived the session that could reach it. Its lines go with it, and
    so do the addresses typed into it, unless an order uses one.

    Returns:
        The number of carts deleted.
    """
    cutoff = timezone.now() - timedelta(days=settings.GUEST_CART_RETENTION_DAYS)
    with transaction.atomic():
        carts = Cart.objects.select_for_update().filter(
            user=None, last_updated_at__lt=cutoff
        )
        address_ids = {
            address_id
            for pair in carts.values_list("shipping_address_id", "billing_address_id")
            for address_id in pair
            if address_id is not None
        }
        count = carts.count()
        carts.delete()
        _delete_guest_addresses(address_ids=address_ids)
    if count:
        logger.info("Deleted %s stale guest cart(s)", count)
    return count


def _set_line(*, cart_id: int, variant: ProductVariant, quantity: int) -> CartLine:
    """Validate and write the variant's line; the caller holds the cart lock.

    Raises:
        ProductUnavailableError or QuantityUnavailableError.
    """
    if not variant.product.is_published:
        raise ProductUnavailableError(variant=variant)
    available = get_available_quantities(variants=[variant])[variant.pk]
    if available is not None and quantity > available:
        raise QuantityUnavailableError(available=available, variant=variant)
    return CartLine.objects.bulk_create(
        [CartLine(cart_id=cart_id, variant=variant, quantity=quantity)],
        update_conflicts=True,
        unique_fields=["cart", "variant"],
        update_fields=["quantity", "last_updated_at"],
    )[0]


def _lock_cart(*, cart_id: int) -> None:
    """Row-lock the cart until commit by bumping its last_updated_at."""
    Cart.objects.filter(pk=cart_id).update(last_updated_at=timezone.now())


def _check_quantity(*, quantity: int, minimum: int) -> None:
    """Raise InvalidQuantityError when quantity is below minimum."""
    if quantity < minimum:
        raise InvalidQuantityError(minimum=minimum)


def _delete_guest_addresses(*, address_ids: Iterable[int | None]) -> None:
    """Delete the addresses no account owns, leaving those an order still uses."""
    ids = {address_id for address_id in address_ids if address_id is not None}
    for address in Address.objects.filter(pk__in=ids, user=None):
        with suppress(ProtectedError):
            address.delete()
