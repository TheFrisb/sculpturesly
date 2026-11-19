from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from accounts.views.mock import ADDRESSES, CUSTOMER


def details(request: HttpRequest) -> HttpResponse:
    """Render the addresses and details page design for a made-up customer.

    Used while the design is worked out: validation and the saved confirmations
    run in the browser, and adding ?empty to the URL shows the page with no saved
    addresses.
    """
    return render(
        request,
        "accounts/pages/details.html",
        {
            "section": "details",
            "customer": CUSTOMER,
            "addresses": [] if "empty" in request.GET else ADDRESSES,
        },
    )
