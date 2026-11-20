from datetime import datetime

from django.contrib.sitemaps import Sitemap
from django.db.models import QuerySet
from django.urls import reverse

from content.models import Post
from content.selectors import list_posts


class PostSitemap(Sitemap):
    """Every published story, for sitemap.xml."""

    def items(self) -> QuerySet[Post]:
        return list_posts()

    def location(self, item: Post) -> str:
        return reverse("blog:post", args=[item.slug])

    def lastmod(self, item: Post) -> datetime:
        return item.last_updated_at
