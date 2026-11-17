from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from accounts.views.mock import CUSTOMER


def details(request: HttpRequest) -> HttpResponse:
    """Render the account details page design for a made-up customer.

    Used while the design is worked out: validation and the saved confirmations
    run in the browser.
    """
    return render(
        request,
        "accounts/pages/details.html",
        {"section": "details", "customer": CUSTOMER},
    )
