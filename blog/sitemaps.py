from datetime import datetime
from typing import Any

from django.db.models import OuterRef, QuerySet, Subquery
from django.urls import reverse

from common.seo import SiteSitemap
from content.models import Post, Topic
from content.selectors import list_posts, list_topics


class PostSitemap(SiteSitemap):
    """Every public story, dated by the last change to what readers see of it."""

    def items(self) -> QuerySet[Post]:
        return list_posts().order_by("pk")

    def location(self, item: Post) -> str:
        return reverse("blog:post", args=[item.slug])

    def lastmod(self, item: Post) -> datetime | None:
        return item.changed_at or item.published_at


class TopicSitemap(SiteSitemap):
    """The topics with enough stories of their own, dated by their newest story."""

    def items(self) -> QuerySet[Topic]:
        dates = list_posts().filter(topic=OuterRef("pk")).values("published_at")
        return (
            list_topics()
            .filter(is_listed=True)
            .annotate(newest_at=Subquery(dates[:1]))
            .order_by("pk")
        )

    def location(self, item: Topic) -> str:
        return reverse("blog:topic", args=[item.slug])

    def lastmod(self, item: Any) -> datetime:
        return item.newest_at
