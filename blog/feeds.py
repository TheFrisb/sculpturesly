from datetime import datetime

from django.contrib.syndication.views import Feed
from django.db.models import QuerySet
from django.urls import reverse

from content.models import Post
from content.prose import to_plain
from content.selectors import list_posts

FEED_SIZE = 20


class LatestPostsFeed(Feed):
    """RSS feed of the newest published stories."""

    title = "The Journal · sculpturesly"
    description = "How bronze is cast, where a sculpture sits best and how to keep it."

    def link(self) -> str:
        return reverse("blog:index")

    def items(self) -> QuerySet[Post]:
        return list_posts()[:FEED_SIZE]

    def item_title(self, item: Post) -> str:
        return to_plain(item.title)

    def item_description(self, item: Post) -> str:
        return item.standfirst

    def item_link(self, item: Post) -> str:
        return reverse("blog:post", args=[item.slug])

    def item_pubdate(self, item: Post) -> datetime | None:
        return item.published_at

    def item_updateddate(self, item: Post) -> datetime:
        return item.last_updated_at

    def item_categories(self, item: Post) -> list[str]:
        return [item.topic.name]
