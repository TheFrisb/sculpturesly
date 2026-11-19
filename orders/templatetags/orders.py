from django import template
from django.urls import reverse

from orders.models import Order

register = template.Library()


@register.simple_tag
def order_path(order: Order) -> str:
    """Return the page where the order's customer can follow it.

    Use in order emails as {% order_path order as path %}: an order of an account
    opens in the account, which asks a signed-out visitor to sign in first; a
    guest order opens on its thank-you page, which its token unlocks.
    """
    if order.user_id is not None:
        return reverse("accounts:order", args=[order.pk])
    return reverse("checkout:thank-you", args=[order.token])
