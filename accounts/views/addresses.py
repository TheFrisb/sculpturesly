from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from accounts.views.mock import ADDRESSES, COUNTRIES, CUSTOMER


def addresses(request: HttpRequest) -> HttpResponse:
    """Render the address book page design with made-up addresses.

    Used while the design is worked out: adding ?empty to the URL shows the page
    with no saved addresses.
    """
    return render(
        request,
        "accounts/pages/addresses.html",
        {
            "section": "addresses",
            "customer": CUSTOMER,
            "addresses": [] if "empty" in request.GET else ADDRESSES,
        },
    )


def address_add(request: HttpRequest) -> HttpResponse:
    """Render the address form design, empty.

    Used while the design is worked out: validation runs in the browser and saving
    only returns to the address book.
    """
    return render(
        request,
        "accounts/pages/address_form.html",
        {"section": "addresses", "customer": CUSTOMER, "countries": COUNTRIES},
    )


def address_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Render the address form design, filled with one of the made-up addresses.

    Used while the design is worked out: validation runs in the browser and saving
    only returns to the address book.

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
            "section": "addresses",
            "customer": CUSTOMER,
            "countries": COUNTRIES,
            "address": found,
        },
    )
