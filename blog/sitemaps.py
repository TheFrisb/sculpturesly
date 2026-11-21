from datetime import datetime
from typing import Any

from django.db.models import Max, QuerySet
from django.urls import reverse
from django.utils import timezone

from common.seo import SiteSitemap
from content.models import Post, Topic
from content.selectors import list_posts


class PostSitemap(SiteSitemap):
    """Every published story, for sitemap.xml."""

    def items(self) -> QuerySet[Post]:
        return list_posts().order_by("pk")

    def location(self, item: Post) -> str:
        return reverse("blog:post", args=[item.slug])

    def lastmod(self, item: Post) -> datetime:
        return item.last_updated_at


class TopicSitemap(SiteSitemap):
    """Every topic that has a published story, dated by its latest change to one."""

    def items(self) -> QuerySet[Topic]:
        return (
            Topic.objects.filter(posts__published_at__lte=timezone.now())
            .annotate(changed_at=Max("posts__last_updated_at"))
            .order_by("pk")
        )

    def location(self, item: Topic) -> str:
        return reverse("blog:topic", args=[item.slug])

    def lastmod(self, item: Any) -> datetime:
        return item.changed_at
