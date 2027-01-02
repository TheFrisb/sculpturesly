from datetime import datetime
from typing import Any

from django.db.models import Max, QuerySet
from django.db.models.functions import Greatest
from django.urls import reverse

from catalog.models import Category, Collection, CollectionGroup, Product
from common.seo import SiteSitemap
from content.selectors import list_posts
from discovery.selectors import (
    get_final_page,
    get_page_url,
    list_open_collections,
    list_open_groups,
)

PAGES = [
    "shop:home",
    "shop:catalog",
    "blog:index",
    "blog:how",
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
    """Sitemap of the fixed pages; the Journal joins with its first public story."""

    def items(self) -> list[str]:
        if list_posts().exists():
            return PAGES
        return [page for page in PAGES if page != "blog:index"]

    def location(self, item: str) -> str:
        return reverse(item)


class CategorySitemap(SiteSitemap):
    def items(self) -> QuerySet[Category]:
        return Category.objects.filter(is_active=True, is_open=True).order_by("pk")

    def location(self, item: Category) -> str:
        return reverse("shop:category", args=[item.slug])


class CollectionSitemap(SiteSitemap):
    """Sitemap of the open collections that have a page of their own."""

    def items(self) -> list[Collection]:
        listed = CollectionGroup.objects.filter(listed_collection__isnull=False)
        collections = list_open_collections().exclude(
            pk__in=listed.values("listed_collection")
        )
        return [
            page
            for page in collections.order_by("pk")
            if get_final_page(page=page) is page
        ]

    def location(self, item: Collection) -> str:
        return get_page_url(page=item)

    def lastmod(self, item: Collection) -> datetime:
        return item.last_updated_at


class CollectionGroupSitemap(SiteSitemap):
    def items(self) -> QuerySet[CollectionGroup]:
        return list_open_groups()

    def location(self, item: CollectionGroup) -> str:
        return get_page_url(page=item)


class ProductSitemap(SiteSitemap):
    """Sitemap of the published products that are not adult.

    lastmod is the latest change to the product, its variants or its images. The items
    are plain rows, because there is one for every piece of the shop.
    """

    def items(self) -> QuerySet[Product, Any]:
        return (
            Product.objects.filter(is_published=True, is_adult=False)
            .annotate(
                changed_at=Greatest(
                    "last_updated_at",
                    Max("variants__last_updated_at"),
                    Max("images__last_updated_at"),
                )
            )
            .order_by("pk")
            .values_list("slug", "changed_at", named=True)
        )

    def location(self, item: Any) -> str:
        return reverse("shop:product", args=[item.slug])

    def lastmod(self, item: Any) -> datetime:
        return item.changed_at
