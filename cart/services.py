import logging
from collections import Counter
from collections.abc import Iterable, Sequence
from contextlib import suppress
from datetime import datetime, timedelta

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
from cart.selectors import get_cart_email, get_cart_summary
from catalog.models import ProductVariant
from common.exceptions import BusinessError
from discounts.selectors import get_voucher_discount
from suppliers.selectors import get_available_quantities

logger = logging.getLogger(__name__)


def add_to_cart(*, cart: Cart, variant: ProductVariant, quantity: int = 1) -> CartLine:
    """Add quantity units of the variant to the cart, on top of any existing line.

    Args:
        cart: Saved cart.
        variant: Variant to add; load product__product_type to save two queries.

    Returns:
        The created or updated line, holding the summed quantity.

    Raises:
        InvalidQuantityError: when quantity is below 1.
        CartGoneError: when the cart was ordered or deleted meanwhile.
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


def add_several_to_cart(
    *, cart: Cart, pieces: Sequence[tuple[ProductVariant, int]]
) -> list[BusinessError | None]:
    """Add several variants to the cart, each as add_to_cart does.

    A piece that cannot be added whole is skipped and the others still go in.

    Args:
        cart: Saved cart.
        pieces: Each variant with its units; load product__product_type of them.

    Returns:
        For each piece None, or the ProductUnavailableError or
        QuantityUnavailableError that kept it out.

    Raises:
        InvalidQuantityError: when a quantity is below 1.
        CartGoneError: when the cart was ordered or deleted meanwhile.
    """
    for _, quantity in pieces:
        _check_quantity(quantity=quantity, minimum=1)
    variants = [variant for variant, _ in pieces]
    with transaction.atomic():
        _lock_cart(cart_id=cart.pk)
        held = dict(
            CartLine.objects.filter(cart=cart, variant__in=variants).values_list(
                "variant_id", "quantity"
            )
        )
        available = get_available_quantities(variants=variants)
        added: dict[int, CartLine] = {}
        refusals: list[BusinessError | None] = []
        for variant, units in pieces:
            quantity = held.get(variant.pk, 0) + units
            limit = available[variant.pk]
            if not variant.product.is_published:
                refusals.append(ProductUnavailableError(variant=variant))
            elif limit is not None and quantity > limit:
                refusals.append(
                    QuantityUnavailableError(available=limit, variant=variant)
                )
            else:
                refusals.append(None)
                held[variant.pk] = quantity
                added[variant.pk] = CartLine(
                    cart=cart, variant=variant, quantity=quantity
                )
        CartLine.objects.bulk_create(
            added.values(),
            update_conflicts=True,
            unique_fields=["cart", "variant"],
            update_fields=["quantity", "last_updated_at"],
        )
    return refusals


def restore_cart_line(
    *, cart: Cart, variant: ProductVariant, quantity: int, added_at: datetime
) -> CartLine:
    """Put a removed line back, as add_to_cart does, with the time it was first added.

    Raises:
        CartGoneError: when the cart was ordered or deleted meanwhile.
        ProductUnavailableError: when the product is not published.
        QuantityUnavailableError: when the summed quantity exceeds stock;
            params carry available.
    """
    with transaction.atomic():
        line = add_to_cart(cart=cart, variant=variant, quantity=quantity)
        CartLine.objects.filter(pk=line.pk).update(created_at=added_at)
        line.created_at = added_at
    return line


def set_cart_line_quantity(*, line: CartLine, quantity: int) -> CartLine | None:
    """Set the line to an absolute quantity; 0 removes it.

    Returns:
        The updated line, or None when it was removed.

    Raises:
        InvalidQuantityError: when quantity is negative.
        CartGoneError: when the cart was ordered or deleted meanwhile.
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


def remove_sold_out_lines(*, cart: Cart) -> int:
    """Delete the lines of which none can be bought any more, and return how many.

    Raises:
        CartGoneError: when the cart was ordered or deleted meanwhile.
    """
    with transaction.atomic():
        _lock_cart(cart_id=cart.pk)
        sold_out = get_cart_summary(
            cart=cart, leaves_sold_out=True, is_shown=False
        ).sold_out
        for priced in sold_out:
            priced.line.delete()
    return len(sold_out)


def merge_carts(*, source: Cart, target: Cart, keep_addresses: bool = False) -> Cart:
    """Merge the source cart into the target and delete the source.

    Both carts are locked in primary key order. A source that a parallel sign-in
    already merged adds nothing. Source addresses without an owner are deleted unless
    the target keeps them or an order uses them.

    Args:
        source: Cart to delete; its customer note takes precedence when set.
        target: Cart to keep; its email and discount code take precedence when set.
        keep_addresses: Copy the source's addresses to a target that has none. Must
            be False on sign-in, where the source may be another person's cart.

    Returns:
        The target, with quantities of shared variants summed and capped at the
        available stock; unpublished and out-of-stock variants are dropped.
    """
    if source.pk == target.pk:
        return target
    with transaction.atomic():
        for cart_id in sorted((source.pk, target.pk)):
            with suppress(CartGoneError):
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

    Unsaved addresses are saved without an owner. Replaced ownerless addresses are
    deleted unless an order uses them.

    Args:
        cart: Saved cart.
        email: Recipient of the order confirmation.
        shipping_address: Delivery address; None when nothing in the cart ships.
        billing_address: Billing address; None when it is the delivery address.

    Raises:
        CartGoneError: when the cart no longer exists, e.g. on a repeated submit
            after the order was placed.
    """
    with transaction.atomic():
        _lock_cart(cart_id=cart.pk)
        cart.refresh_from_db(fields=["shipping_address", "billing_address"])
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
    """Apply a discount code to the cart, or remove the current one when empty.

    Only a valid code is stored. It is validated again whenever the cart is priced,
    and by place_order with its voucher locked.

    Args:
        cart: Saved cart.
        code: Code as typed; case and surrounding spaces are ignored.

    Returns:
        The cart holding the voucher's code as written in the admin, or no code.

    Raises:
        BusinessError: when the code breaks a rule of get_voucher_discount.
    """
    code = code.strip()
    if code:
        discount = get_voucher_discount(
            code=code,
            subtotal=get_cart_summary(
                cart=cart, is_orderable=True, is_shown=False
            ).subtotal,
            user=cart.user,
            email=get_cart_email(cart=cart),
        )
        code = discount.voucher.code
    Cart.objects.filter(pk=cart.pk).update(
        discount_code=code, last_updated_at=timezone.now()
    )
    cart.discount_code = code
    return cart


def delete_cart(*, cart: Cart) -> None:
    """Delete a cart with its ownerless addresses, unless an order uses them."""
    with transaction.atomic():
        address_ids = {cart.shipping_address_id, cart.billing_address_id}
        cart.delete()
        _delete_guest_addresses(address_ids=address_ids)


def empty_ordered_lines(*, cart: Cart, waiting: Iterable[CartLine]) -> None:
    """Delete an ordered cart, or keep it with the lines the order left out.

    The addresses, the note and the discount code went with the order, so a cart that
    stays loses them.

    Args:
        cart: Row-locked by the caller.
        waiting: Lines that the order did not take.
    """
    kept = [line.pk for line in waiting]
    if not kept:
        cart.delete()
        return
    CartLine.objects.filter(cart=cart).exclude(pk__in=kept).delete()
    Cart.objects.filter(pk=cart.pk).update(
        shipping_address=None,
        billing_address=None,
        discount_code="",
        customer_note="",
        last_updated_at=timezone.now(),
    )


def delete_stale_guest_carts() -> int:
    """Delete guest carts not updated for GUEST_CART_RETENTION_DAYS.

    Their lines are deleted too, as are their ownerless addresses unless an order
    uses them.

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
    """Validate and upsert the variant's line; the caller holds the cart lock.

    Raises:
        ProductUnavailableError: when the product is not published.
        QuantityUnavailableError: when quantity exceeds stock.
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
    """Row-lock the cart until commit by bumping its last_updated_at.

    Raises:
        CartGoneError: when the cart no longer exists.
    """
    if not Cart.objects.filter(pk=cart_id).update(last_updated_at=timezone.now()):
        raise CartGoneError()


def _check_quantity(*, quantity: int, minimum: int) -> None:
    if quantity < minimum:
        raise InvalidQuantityError(minimum=minimum)


def _delete_guest_addresses(*, address_ids: Iterable[int | None]) -> None:
    """Delete the ownerless addresses among address_ids that no order uses."""
    ids = {address_id for address_id in address_ids if address_id is not None}
    for address in Address.objects.filter(pk__in=ids, user=None):
        with suppress(ProtectedError):
            address.delete()
