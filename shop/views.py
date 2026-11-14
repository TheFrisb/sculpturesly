from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def home(request: HttpRequest) -> HttpResponse:
    """Render the storefront home page."""
    return render(request, "shop/pages/home.html")
