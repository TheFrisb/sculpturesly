from django.http import HttpRequest, HttpResponse

from shop.copy.legal import (
    COOKIES,
    COOKIES_UPDATED,
    MOMENTS,
    PRIVACY,
    PRIVACY_UPDATED,
    TERMS,
    TERMS_UPDATED,
)
from shop.views.help import render_help


def terms(request: HttpRequest) -> HttpResponse:
    """Render the terms page."""
    return render_help(
        request, "terms", sections=TERMS, moments=MOMENTS, updated=TERMS_UPDATED
    )


def privacy(request: HttpRequest) -> HttpResponse:
    """Render the privacy page."""
    return render_help(request, "privacy", sections=PRIVACY, updated=PRIVACY_UPDATED)


def cookies(request: HttpRequest) -> HttpResponse:
    """Render the cookies page, which holds the switches for statistics and ads."""
    return render_help(request, "cookies", sections=COOKIES, updated=COOKIES_UPDATED)
