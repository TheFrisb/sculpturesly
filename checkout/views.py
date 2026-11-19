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


ORDER = {
    "number": 1043,
    "placed": "18 November 2026",
    "first_name": "Ada",
    "email": "ada@example.com",
    "summary": "The Standing Heron and the Running Greyhound",
    "dispatch": "Within 3 to 5 working days",
    "lines": [
        {
            "title": "Standing Heron",
            "detail": "Bronze · 93 cm",
            "quantity": 1,
            "total": "415.00 EUR",
            "image": "shop/images/product/related/heron-600.avif",
        },
        {
            "title": "Running Greyhound",
            "detail": "Bronze · 48 cm",
            "quantity": 1,
            "total": "365.00 EUR",
            "image": "shop/images/product/related/greyhound-600.avif",
        },
    ],
    "subtotal": "780.00 EUR",
    "delivery": "12.00 EUR",
    "total": "792.00 EUR",
    "shipping_address": {
        "first_name": "Ada",
        "last_name": "Lovelace",
        "street": "Keizersgracht 214",
        "postcode": "1016 DZ",
        "city": "Amsterdam",
        "country": "Netherlands",
    },
    "steps": [
        {
            "label": "Confirmed",
            "when": "Today",
            "note": "Your confirmation is in your inbox.",
        },
        {
            "label": "Prepared",
            "when": "Within 3 to 5 working days",
            "note": "We check and pack each piece by hand.",
        },
        {
            "label": "Shipped",
            "when": "Tracking by email",
            "note": "The link arrives the moment the parcel leaves.",
        },
        {
            "label": "Delivered",
            "when": "2 to 4 working days later",
            "note": "The carrier calls before bringing large pieces.",
        },
    ],
}

SUGGESTIONS = [
    {"slug": "bull", "name": "Murano Bull", "detail": "Glass · 48 cm"},
    {"slug": "bulldog", "name": "Bulldog in Sunglasses", "detail": "Resin · 60 cm"},
    {"slug": "lamp", "name": "Tiffany Table Lamp", "detail": "Stained glass · 63 cm"},
    {"slug": "vase", "name": "Peony Cameo Vase", "detail": "Cameo glass · 33 cm"},
]


def thank_you_mock(request: HttpRequest) -> HttpResponse:
    """Render the thank-you page design for a made-up paid order.

    Used while the design is worked out: the page shows a guest by default,
    adding ?account to the URL shows it for a signed-in customer, and adding
    ?pending shows it while the payment is still being confirmed.
    """
    context = {
        "order": ORDER,
        "is_paid": "pending" not in request.GET,
        "suggestions": SUGGESTIONS,
    }
    if "account" in request.GET:
        context["customer"] = {"first_name": ORDER["first_name"]}

    return render(request, "checkout/pages/thank_you.html", context)
