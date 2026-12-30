from django.http import Http404, HttpRequest, HttpResponse
from django.urls import reverse

from catalog.models import Category, Collection, CollectionGroup, SlugRedirect
from catalog.selectors import find_product_by_sku_ending, get_active_category_path
from common.seo import moved_permanently
from discovery.selectors import get_page_url
from shop.views import listing

CATEGORY = "category"
COLLECTION = "collection"

PAGES = {
    "about": "shop:our-story",
    "contact": "shop:contact",
    "faq": "shop:questions",
    "privacy-policy": "shop:privacy",
    "terms-of-service": "shop:terms",
}
CATEGORIES = {
    "animals": (CATEGORY, "animals"),
    "art-deco-art-nouveau": (COLLECTION, "art-deco"),
    "bells": (CATEGORY, "door-knockers-bells"),
    "bird-baths-and-feeders": (CATEGORY, "bird-baths"),
    "bookends": (CATEGORY, "bookends"),
    "bronze": (COLLECTION, "bronze"),
    "bronzes": (COLLECTION, "bronze"),
    "candle-holders": (CATEGORY, "candle-holders"),
    "cast-iron": (COLLECTION, "cast-iron"),
    "children": (CATEGORY, "children"),
    "classic-mirrors": (CATEGORY, "mirrors"),
    "dancers": (CATEGORY, "dancers"),
    "door-knockers": (CATEGORY, "door-knockers-bells"),
    "figurines-and-sculptures": (CATEGORY, "sculptures"),
    "fountains": (CATEGORY, "fountains"),
    "fountains-and-bird-baths": (CATEGORY, "fountains"),
    "fountains-and-water-pillars": (CATEGORY, "fountains"),
    "garden-and-patio": (CATEGORY, "garden"),
    "garden-furniture": (CATEGORY, "benches-tables"),
    "glass-works": (COLLECTION, "glass"),
    "goblins": (CATEGORY, "goblins-fantasy"),
    "lanterns": (CATEGORY, "lanterns"),
    "lighting": (CATEGORY, "lighting"),
    "maritime": (COLLECTION, "nautical"),
    "mirrors": (CATEGORY, "mirrors"),
    "miscellaneous-5": (CATEGORY, "curiosities"),
    "modern": (COLLECTION, "modern-abstract"),
    "money-banks": (CATEGORY, "money-boxes"),
    "mythology": (CATEGORY, "mythology-religion"),
    "outdoor-garden": (CATEGORY, "garden"),
    "resin-and-mgo-decorations": (COLLECTION, "resin"),
    "sculptures": (CATEGORY, "sculptures"),
    "steampunk": (COLLECTION, "industrial-steampunk"),
    "tiffany-style-lamps": (COLLECTION, "tiffany-style"),
    "wall-decor": (CATEGORY, "wall-decor"),
}
COLLECTIONS = {
    "animal-sculptures": (CATEGORY, "animals"),
    "art-deco": (COLLECTION, "art-deco"),
    "outdoor-garden": (CATEGORY, "garden"),
    "tiffany-lamps-lighting": (COLLECTION, "tiffany-style"),
}
NEW_ARRIVALS = "new-arrivals"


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


def category(request: HttpRequest, slug: str) -> HttpResponse:
    """Redirect one of CATEGORIES of the former shop to the page that took its place.

    Raises:
        Http404: when it has no counterpart that is online.
    """
    if slug not in CATEGORIES:
        raise Http404
    kind, successor = CATEGORIES[slug]
    return moved_permanently(request, _find_url(kind=kind, slug=successor))


def collection(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the index page with the slug, or redirect a former collection.

    The former shop kept its collections at the addresses of today's index pages, so
    one of COLLECTIONS redirects only while no index page has its slug.

    Raises:
        Http404: when neither has the slug, or the counterpart is offline.
    """
    is_former = slug in COLLECTIONS or slug == NEW_ARRIVALS
    if not is_former or CollectionGroup.objects.filter(slug=slug).exists():
        return listing.collection_group(request, slug=slug)
    if slug == NEW_ARRIVALS:
        return catalog(request)
    kind, successor = COLLECTIONS[slug]
    return moved_permanently(request, _find_url(kind=kind, slug=successor))


def _find_url(*, kind: str, slug: str) -> str:
    """Return the final address of a category or collection, also by a former slug.

    A closed category gives its nearest active one.

    Raises:
        Http404: when no page that is online answers for it.
    """
    pages = Category.objects.all() if kind == CATEGORY else Collection.objects.all()
    page = pages.filter(slug=slug).first()
    if page is None:
        moved = (
            SlugRedirect.objects.filter(old_slug=slug)
            .exclude(**{kind: None})
            .select_related(kind)
            .first()
        )
        page = getattr(moved, kind, None)
    if isinstance(page, Category):
        path = get_active_category_path(category=page)
        page = path[-1] if path else None
    elif isinstance(page, Collection) and not page.is_published:
        page = None
    if page is None:
        raise Http404
    return get_page_url(page=page)
