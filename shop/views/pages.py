from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def our_story(request: HttpRequest) -> HttpResponse:
    """Render the Our story page."""
    return render(request, "shop/pages/our_story.html")


def contact(request: HttpRequest) -> HttpResponse:
    """Render the contact page design.

    Used while the design is worked out: validation and the sent confirmation run
    in the browser and no message is delivered.
    """
    return render(request, "shop/pages/contact.html")
