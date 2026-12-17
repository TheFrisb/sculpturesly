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
    """Sitemap of the static pages."""

    def items(self) -> list[str]:
        return PAGES

    def location(self, item: str) -> str:
        return reverse(item)


class CategorySitemap(SiteSitemap):
    """Sitemap of the active categories."""

    def items(self) -> QuerySet[Category]:
        return Category.objects.filter(is_active=True).order_by("pk")

    def location(self, item: Category) -> str:
        return reverse("shop:category", args=[item.slug])


class CollectionSitemap(SiteSitemap):
    """Sitemap of the published collections."""

    def items(self) -> QuerySet[Collection]:
        return Collection.objects.filter(is_published=True).order_by("pk")

    def location(self, item: Collection) -> str:
        return reverse("shop:collection", args=[item.slug])

    def lastmod(self, item: Collection) -> datetime:
        return item.last_updated_at


class ProductSitemap(SiteSitemap):
    """Sitemap of the published products that are not adult.

    lastmod is the latest change to the product, its variants or its images.
    """

    def items(self) -> QuerySet[Product]:
        return (
            Product.objects.filter(is_published=True, is_adult=False)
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
