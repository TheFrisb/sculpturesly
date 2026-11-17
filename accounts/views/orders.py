from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from accounts.views.mock import CUSTOMER, ORDERS


def orders(request: HttpRequest) -> HttpResponse:
    """Render the order history page design with made-up orders.

    Used while the design is worked out: adding ?empty to the URL shows the page
    for a customer who has not ordered yet.
    """
    return render(
        request,
        "accounts/pages/orders.html",
        {
            "section": "orders",
            "customer": CUSTOMER,
            "orders": [] if "empty" in request.GET else ORDERS,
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
