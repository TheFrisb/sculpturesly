from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.views.mock import CUSTOMER, ORDERS, SUGGESTIONS


def orders(request: HttpRequest) -> HttpResponse:
    """Render the account home page design with made-up orders.

    Used while the design is worked out: adding ?empty to the URL shows the page
    for a customer who has not ordered yet.
    """
    found = [] if "empty" in request.GET else ORDERS
    open_orders = [order for order in found if order.get("is_open")]

    return render(
        request,
        "accounts/pages/orders.html",
        {
            "section": "orders",
            "customer": {**CUSTOMER, "order_count": len(found)},
            "greeting": _greeting(),
            "lead_order": next(
                (order for order in open_orders if order.get("news")), None
            ),
            "open_orders": open_orders,
            "past_orders": [order for order in found if not order.get("is_open")],
            "suggestions": SUGGESTIONS,
        },
    )


def order(request: HttpRequest, number: int) -> HttpResponse:
    """Render the order page design for one of the made-up orders.

    Used while the design is worked out: each made-up order shows a different
    status.

    Raises:
        Http404: When no made-up order has that number.
    """
    found = next((order for order in ORDERS if order["number"] == number), None)
    if found is None:
        raise Http404

    return render(
        request,
        "accounts/pages/order.html",
        {"section": "orders", "customer": CUSTOMER, "order": found},
    )


def _greeting() -> str:
    """Return the greeting that fits the current local hour."""
    hour = timezone.localtime().hour
    if 5 <= hour < 12:
        return "Good morning"
    if 12 <= hour < 18:
        return "Good afternoon"
    return "Good evening"
