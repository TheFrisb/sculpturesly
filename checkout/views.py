from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

COUNTRIES = [
    {"code": "AT", "name": "Austria", "price": "24.00", "days": "4 to 7"},
    {"code": "BE", "name": "Belgium", "price": "18.00", "days": "3 to 5"},
    {"code": "FR", "name": "France", "price": "24.00", "days": "4 to 7"},
    {"code": "DE", "name": "Germany", "price": "18.00", "days": "3 to 5"},
    {"code": "IE", "name": "Ireland", "price": "32.00", "days": "5 to 8"},
    {"code": "IT", "name": "Italy", "price": "32.00", "days": "5 to 8"},
    {"code": "NL", "name": "Netherlands", "price": "12.00", "days": "2 to 4"},
    {"code": "ES", "name": "Spain", "price": "32.00", "days": "5 to 8"},
    {"code": "GB", "name": "United Kingdom", "price": "", "days": ""},
]


def checkout_mock(request: HttpRequest) -> HttpResponse:
    """Render the checkout page design with made-up delivery prices per country.

    Used while the design is worked out: the order summary follows the mock side
    cart, and validation, totals and the payment handoff run in the browser.
    """
    return render(request, "checkout/pages/checkout.html", {"countries": COUNTRIES})
