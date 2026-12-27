from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse

from catalog.selectors import find_product_by_sku_ending
from common.seo import moved_permanently

PAGES = {
    "about": "shop:our-story",
    "contact": "shop:contact",
    "privacy-policy": "shop:privacy",
    "terms-of-service": "shop:terms",
}


def catalog(request: HttpRequest) -> HttpResponse:
    """Redirect the former shop's list of all pieces to the current one."""
    return moved_permanently(request, reverse("shop:catalog"))


def product(request: HttpRequest, slug: str) -> HttpResponse:
    """Redirect a piece's address in the former shop, which ended in its SKU.

    Raises:
        Http404: when no product has the SKU.
    """
    product = find_product_by_sku_ending(slug=slug)
    if product is None:
        raise Http404
    return moved_permanently(request, reverse("shop:product", args=[product.slug]))


def page(request: HttpRequest, slug: str) -> HttpResponse:
    """Redirect one of PAGES of the former shop to the page that took its place.

    Raises:
        Http404: when it has no counterpart.
    """
    if slug not in PAGES:
        raise Http404
    return moved_permanently(request, reverse(PAGES[slug]))
