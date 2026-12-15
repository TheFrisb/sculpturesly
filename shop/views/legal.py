from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from shop.copy.legal import (
    COOKIE_PROMISES,
    COOKIES,
    COOKIES_UPDATED,
    PRIVACY,
    PRIVACY_HABITS,
    PRIVACY_QUESTIONS,
    PRIVACY_UPDATED,
    TERMS,
    TERMS_UPDATED,
)


def terms(request: HttpRequest) -> HttpResponse:
    """Render the terms and conditions page.

    The copy is a draft: the company details, the refund period and the governing law
    are still marked blanks.
    """
    return render(
        request,
        "shop/pages/legal.html",
        {
            "page": "terms",
            "title": "Terms & conditions",
            "photo": "stag-night",
            "eyebrow": "The small print",
            "lead": "Terms &",
            "tail": "conditions.",
            "intro": (
                "What you agree to when you buy from sculpturesly, and what we "
                "agree to in return."
            ),
            "updated": TERMS_UPDATED,
            "sections": TERMS,
            "help": {
                "lead": "A question about these",
                "tail": "terms?",
                "note": "Tell us which part and we’ll explain it.",
            },
        },
    )


def privacy(request: HttpRequest) -> HttpResponse:
    """Render the privacy policy page.

    The copy is a draft: the company details, service providers, ad platform companies,
    font hosting, retention periods and data protection authority are still marked.
    """
    return render(
        request,
        "shop/pages/privacy.html",
        {
            "updated": PRIVACY_UPDATED,
            "questions": PRIVACY_QUESTIONS,
            "habits": PRIVACY_HABITS,
            "sections": PRIVACY,
            "help": {
                "lead": "A question about your",
                "tail": "data?",
                "note": "Ask us what we hold about you, or ask us to delete it.",
            },
        },
    )


def cookies(request: HttpRequest) -> HttpResponse:
    """Render the cookie policy page.

    The copy is a draft: the font hosting and the ad cookies' lifetimes are still
    marked.
    """
    return render(
        request,
        "shop/pages/legal.html",
        {
            "page": "cookies",
            "title": "Cookies",
            "photo": "heron-night",
            "eyebrow": "Cookie policy",
            "lead": "Two we need.",
            "tail": "The rest we ask for.",
            "intro": (
                "We set the two cookies the shop cannot run without. Those for "
                "visitor statistics and for ads come only if you agree, and you "
                "can choose one without the other."
            ),
            "updated": COOKIES_UPDATED,
            "promises": COOKIE_PROMISES,
            "sections": COOKIES,
            "help": {
                "lead": "A question about",
                "tail": "cookies?",
                "note": "Ask us and we’ll explain what each one does.",
            },
        },
    )
