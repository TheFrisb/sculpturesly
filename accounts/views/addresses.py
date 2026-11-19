from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from accounts.views.mock import ADDRESSES, COUNTRIES, CUSTOMER


def address_add(request: HttpRequest) -> HttpResponse:
    """Render the address form design, empty.

    Used while the design is worked out: validation runs in the browser and saving
    only returns to the details page.
    """
    return render(
        request,
        "accounts/pages/address_form.html",
        {"section": "details", "customer": CUSTOMER, "countries": COUNTRIES},
    )


def address_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Render the address form design, filled with one of the made-up addresses.

    Used while the design is worked out: validation runs in the browser and saving
    only returns to the details page.

    Raises:
        Http404: When no made-up address has that id.
    """
    found = next((address for address in ADDRESSES if address["id"] == pk), None)
    if found is None:
        raise Http404

    return render(
        request,
        "accounts/pages/address_form.html",
        {
            "section": "details",
            "customer": CUSTOMER,
            "countries": COUNTRIES,
            "address": found,
        },
    )
