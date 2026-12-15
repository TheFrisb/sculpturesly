from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from shipping.selectors import list_delivery_destinations
from shop.copy.help import (
    DELIVERY_ANSWERS,
    DELIVERY_STAGES,
    QUESTIONS,
    RETURN_ANSWERS,
    RETURN_SECTIONS,
    RETURN_STAGES,
)


def delivery(request: HttpRequest) -> HttpResponse:
    """Render the delivery page with the countries the shipping rates cover."""
    destinations = list_delivery_destinations()
    half = (len(destinations) + 1) // 2
    return render(
        request,
        "shop/pages/delivery.html",
        {
            "page": "delivery",
            "title": "Delivery",
            "photo": "horse-night",
            "lead": "Insured to",
            "tail": "your door.",
            "intro": (
                "Every piece is dispatched within 3 to 5 working days and travels "
                "insured and tracked, anywhere in the EU."
            ),
            "stages": DELIVERY_STAGES,
            "answers": DELIVERY_ANSWERS,
            "destinations": destinations,
            "destination_columns": [destinations[:half], destinations[half:]],
            "help": {
                "lead": "Waiting for a",
                "tail": "parcel?",
                "note": "Tell us your order number and we look into it.",
            },
        },
    )


def returns(request: HttpRequest) -> HttpResponse:
    """Render the returns page.

    Used while the wording is a draft: the marked blanks wait for who pays the
    return journey and how quickly a refund is made.
    """
    return render(
        request,
        "shop/pages/returns.html",
        {
            "page": "returns",
            "title": "Returns",
            "photo": "greyhound-night",
            "lead": "Changed your",
            "tail": "mind?",
            "intro": (
                "You have 14 days from delivery to send a piece back, without "
                "giving a reason, and we refund the full price."
            ),
            "stages": RETURN_STAGES,
            "sections": RETURN_SECTIONS,
            "answers": RETURN_ANSWERS,
            "help": {
                "lead": "Sending a piece",
                "tail": "back?",
                "note": "Tell us your order number and we arrange the return.",
            },
        },
    )


def questions(request: HttpRequest) -> HttpResponse:
    """Render the questions and answers page."""
    return render(
        request,
        "shop/pages/questions.html",
        {
            "page": "questions",
            "title": "Questions & answers",
            "photo": "heron-night",
            "lead": "Questions,",
            "tail": "answered.",
            "intro": (
                "What people ask before they order and while they wait. If yours "
                "is missing, write to us."
            ),
            "groups": QUESTIONS,
            "help": {
                "lead": "Didn’t find",
                "tail": "yours?",
                "note": "Ask us and we’ll write back.",
            },
        },
    )
