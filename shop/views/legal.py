from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from shop.copy.legal import (
    COOKIE_PROMISES,
    COOKIES,
    COOKIES_UPDATED,
    PRIVACY,
    PRIVACY_PROMISES,
    PRIVACY_UPDATED,
    TERMS,
    TERMS_UPDATED,
)

HEROES: dict[str, dict[str, Any]] = {
    "terms": {
        "eyebrow": "The small print",
        "lead": "Terms &",
        "tail": "conditions.",
        "intro": (
            "What you agree to when you buy from Sculpturesly, and what we "
            "agree to in return."
        ),
        "updated": TERMS_UPDATED,
    },
    "privacy": {
        "eyebrow": "Privacy policy",
        "lead": "Your data,",
        "tail": "in plain words.",
        "intro": (
            "What we collect when you shop here, who else sees it, how long "
            "we keep it and how to have it deleted."
        ),
        "updated": PRIVACY_UPDATED,
    },
    "cookies": {
        "eyebrow": "Cookie policy",
        "lead": "Three we need.",
        "tail": "The rest we ask for.",
        "intro": (
            "We set the three cookies the shop cannot run without. Those for "
            "visitor statistics and for ads come only if you agree, and you "
            "can choose one without the other."
        ),
        "updated": COOKIES_UPDATED,
    },
}


def _render(request: HttpRequest, *, page: str, **context: Any) -> HttpResponse:
    """Render a legal page with every page's hero, so all three share one height."""
    heroes = [{"page": name, **hero} for name, hero in HEROES.items()]
    return render(
        request,
        "shop/pages/legal.html",
        {"page": page, "heroes": heroes, **HEROES[page], **context},
    )


def terms(request: HttpRequest) -> HttpResponse:
    """Render the terms and conditions page."""
    return _render(
        request,
        page="terms",
        title="Terms & conditions",
        photo="stag-night",
        sections=TERMS,
        help={
            "lead": "A question about these",
            "tail": "terms?",
            "note": "Tell us which part and we’ll explain it.",
        },
    )


def privacy(request: HttpRequest) -> HttpResponse:
    """Render the privacy policy page."""
    return _render(
        request,
        page="privacy",
        title="Privacy",
        photo="horse-night",
        promises=PRIVACY_PROMISES,
        sections=PRIVACY,
        help={
            "lead": "A question about your",
            "tail": "data?",
            "note": "Ask us what we hold about you, or ask us to delete it.",
        },
    )


def cookies(request: HttpRequest) -> HttpResponse:
    """Render the cookie policy page."""
    return _render(
        request,
        page="cookies",
        title="Cookies",
        photo="heron-night",
        promises=COOKIE_PROMISES,
        sections=COOKIES,
        help={
            "lead": "A question about",
            "tail": "cookies?",
            "note": "Ask us and we’ll explain what each one does.",
        },
    )
