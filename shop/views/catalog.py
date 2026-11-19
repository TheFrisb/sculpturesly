from django.core.paginator import Paginator
from django.db.models import Min
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render

from catalog.models import Category, Product, ProductImage, ProductVariant
from common.htmx import render_page

PAGE_SIZE = 24
SORTS = {
    "newest": ["-published_at", "-pk"],
    "price": ["min_price", "pk"],
    "-price": ["-min_price", "-pk"],
}
SELECTED_PIECES = {
    "MG-75": {
        "name": "Murano Bull",
        "material": "Glass",
        "size_cm": 48,
        "hover": "bull",
    },
    "TA-132": {
        "name": "Tiffany Table Lamp",
        "material": "Stained glass",
        "size_cm": 63,
        "hover": "lamp",
    },
    "GV-87": {
        "name": "Peony Cameo Vase",
        "material": "Cameo glass",
        "size_cm": 33,
        "hover": "vase",
    },
    "HL-228": {
        "name": "Bulldog in Sunglasses",
        "material": "Resin",
        "size_cm": 60,
        "hover": "bulldog",
    },
}
ROOMS = [
    {
        "slug": "garden",
        "title": "Garden & Terrace",
        "text": "Fountains, benches, large bronzes",
        "alt": "Bronze heron fountain beside a pond on a stone terrace",
        "pin_left": 60,
        "pin_top": 37,
        "piece": "Heron Fountain",
        "detail": "Bronze · 93 cm",
        "price": "671.50 EUR",
    },
    {
        "slug": "living-room",
        "title": "Living Room",
        "text": "For shelves, mantels and sideboards",
        "alt": "Bronze art deco horse on an oak sideboard",
        "pin_left": 58,
        "pin_top": 38,
        "piece": "Art Deco Horse",
        "detail": "Bronze · 50 cm",
        "price": "382.23 EUR",
    },
    {
        "slug": "study",
        "title": "Study & Desk",
        "text": "Instruments, bookends, small bronzes",
        "alt": "Brass telescope on a tripod beside a writing desk",
        "pin_left": 64,
        "pin_top": 27,
        "piece": "Brass Telescope on Stand",
        "detail": "Brass and wood · 154 cm",
        "price": "330.58 EUR",
    },
    {
        "slug": "hallway",
        "title": "Hallway & Entrance",
        "text": "Mirrors, columns, statement pieces",
        "alt": "Bronze stag on a console table under a round mirror",
        "pin_left": 74,
        "pin_top": 30,
        "piece": "Stag on a Rock",
        "detail": "Bronze · 38 cm",
        "price": "309.93 EUR",
    },
]


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page design with its hand-picked products and rooms."""
    skus = dict(
        ProductVariant.objects.filter(sku__in=SELECTED_PIECES).values_list(
            "product_id", "sku"
        )
    )
    products = (
        Product.objects.filter(pk__in=skus)
        .annotate(min_price=Min("variants__price"))
        .prefetch_related("images")
    )
    by_sku = {skus[product.pk]: product for product in products}
    selected = [
        {"product": by_sku[sku], **piece}
        for sku, piece in SELECTED_PIECES.items()
        if sku in by_sku
    ]
    context = {"selected": selected, "rooms": ROOMS}
    return render(request, "shop/pages/home.html", context)


def category(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a category's published products; htmx gets only the product grid."""
    category = get_object_or_404(Category, slug=slug, is_active=True)
    sort = request.GET.get("sort", "")
    if sort not in SORTS:
        sort = "newest"
    products = (
        Product.objects.filter(category=category, is_published=True)
        .annotate(min_price=Min("variants__price"))
        .prefetch_related("images")
        .order_by(*SORTS[sort])
    )
    context = {
        "category": category,
        "children": Category.objects.filter(parent=category, is_active=True),
        "page": Paginator(products, PAGE_SIZE).get_page(request.GET.get("page")),
        "sort": sort,
    }
    return render_page(request, "shop/pages/category.html", context, partial="grid")


def product_mock(request: HttpRequest) -> HttpResponse:
    """Render the static product page used while its design is worked out."""
    return render(request, "shop/pages/product.html")


def product(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a published product with its variants and images."""
    product = get_object_or_404(
        Product.objects.select_related("category"), slug=slug, is_published=True
    )
    context = {
        "product": product,
        "variants": ProductVariant.objects.filter(product=product),
        "images": ProductImage.objects.filter(product=product),
    }
    return render(request, "shop/pages/product.html", context)
