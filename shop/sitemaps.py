from datetime import datetime
from typing import Any

from django.db.models import Max, QuerySet
from django.db.models.functions import Greatest
from django.urls import reverse

from catalog.models import Category, Collection, Product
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


class CollectionSitemap(SiteSitemap):
    """Every published collection, for sitemap.xml."""

    def items(self) -> QuerySet[Collection]:
        return Collection.objects.filter(is_published=True).order_by("pk")

    def location(self, item: Collection) -> str:
        return reverse("shop:collection", args=[item.slug])

    def lastmod(self, item: Collection) -> datetime:
        return item.last_updated_at


class ProductSitemap(SiteSitemap):
    """Every published product, for sitemap.xml.

    A product's date is the latest change to it, its variants or its photos, so
    a new price or picture counts.
    """

    def items(self) -> QuerySet[Product]:
        return (
            Product.objects.filter(is_published=True)
            .annotate(
                changed_at=Greatest(
                    "last_updated_at",
                    Max("variants__last_updated_at"),
                    Max("images__last_updated_at"),
                )
            )
            .only("slug", "last_updated_at")
            .order_by("pk")
        )

    def location(self, item: Product) -> str:
        return reverse("shop:product", args=[item.slug])

    def lastmod(self, item: Any) -> datetime:
        return item.changed_at
