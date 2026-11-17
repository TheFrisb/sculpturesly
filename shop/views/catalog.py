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
SELECTED_SKUS = [
    "YY-1",
    "MG-75",
    "TA-132",
    "TBD-52",
    "TBE-52",
    "GV-87",
    "IM-10",
    "HL-228",
]


def home(request: HttpRequest) -> HttpResponse:
    """Render the storefront home page with its hand-picked products."""
    positions = {
        product_id: SELECTED_SKUS.index(sku)
        for sku, product_id in ProductVariant.objects.filter(
            sku__in=SELECTED_SKUS
        ).values_list("sku", "product_id")
    }
    products = (
        Product.objects.filter(pk__in=positions)
        .annotate(min_price=Min("variants__price"))
        .prefetch_related("images")
    )
    selected = sorted(products, key=lambda product: positions[product.pk])
    return render(request, "shop/pages/home.html", {"selected_products": selected})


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
