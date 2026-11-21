from datetime import datetime

from django.db.models import QuerySet
from django.urls import reverse

from catalog.models import Category, Product
from common.seo import SiteSitemap

PAGES = [
    "shop:home",
    "shop:catalog",
    "blog:index",
    "shop:our-story",
    "shop:delivery",
    "shop:returns",
    "shop:questions",
    "shop:contact",
    "shop:terms",
    "shop:privacy",
    "shop:cookies",
]


class PageSitemap(SiteSitemap):
    """The pages that have one fixed address, for sitemap.xml."""

    def items(self) -> list[str]:
        return PAGES

    def location(self, item: str) -> str:
        return reverse(item)


class CategorySitemap(SiteSitemap):
    """Every active category, for sitemap.xml."""

    def items(self) -> QuerySet[Category]:
        return Category.objects.filter(is_active=True).order_by("pk")

    def location(self, item: Category) -> str:
        return reverse("shop:category", args=[item.slug])


class ProductSitemap(SiteSitemap):
    """Every published product, for sitemap.xml."""

    def items(self) -> QuerySet[Product]:
        return (
            Product.objects.filter(is_published=True)
            .only("slug", "last_updated_at")
            .order_by("pk")
        )

    def location(self, item: Product) -> str:
        return reverse("shop:product", args=[item.slug])

    def lastmod(self, item: Product) -> datetime:
        return item.last_updated_at
