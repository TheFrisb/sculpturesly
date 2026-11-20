from django import template
from django.urls import reverse

from orders.models import Order

register = template.Library()


@register.simple_tag
def order_path(order: Order) -> str:
    """Return the page where the order's customer can follow it."""
    if order.user_id is not None:
        return reverse("accounts:order", args=[order.pk])
    return reverse("checkout:thank-you", args=[order.token])
