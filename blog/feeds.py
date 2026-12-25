from datetime import datetime
from typing import Any

from django.contrib.syndication.views import Feed
from django.db.models import Prefetch, QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.feedgenerator import Enclosure

from blog.copy import FRONT_DESCRIPTION, NAME
from common.seo import SITE_NAME, absolute_url, moved_permanently
from content.models import Post, SharePicture, Topic
from content.prose import drop_hidden_letters
from content.selectors import (
    get_moved_topic,
    list_posts,
    list_share_pictures,
    list_topics,
)

FEED_SIZE = 20


class JournalFeed(Feed):
    """The newest stories, each with its upright picture, as Pinterest reads them."""

    title: Any = f"{NAME} · {SITE_NAME}"
    description: Any = FRONT_DESCRIPTION

    def link(self, topic: Topic | None) -> str:
        return (
            reverse("blog:topic", args=[topic.slug]) if topic else reverse("blog:index")
        )

    def items(self, topic: Topic | None) -> QuerySet[Post]:
        upright = list_share_pictures().filter(shape=SharePicture.Shape.UPRIGHT)
        posts = list_posts(topic=topic).prefetch_related(
            Prefetch("share_pictures", queryset=upright)
        )
        return posts[:FEED_SIZE]

    def item_title(self, item: Post) -> str:
        return drop_hidden_letters(item.title)

    def item_description(self, item: Post) -> str:
        return drop_hidden_letters(item.standfirst)

    def item_link(self, item: Post) -> str:
        return reverse("blog:post", args=[item.slug])

    def item_pubdate(self, item: Post) -> datetime | None:
        return item.published_at

    def item_updateddate(self, item: Post) -> datetime | None:
        return item.updated_at or item.published_at

    def item_categories(self, item: Post) -> list[str]:
        return [drop_hidden_letters(item.topic.name)] if item.topic else []

    def item_enclosures(self, item: Post) -> list[Enclosure]:
        enclosures = [_enclose(picture) for picture in item.share_pictures.all()]
        return [enclosure for enclosure in enclosures if enclosure is not None]


class TopicFeed(JournalFeed):
    """The newest stories of one topic. Its former address leads to the present one."""

    def __call__(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        slug = kwargs["slug"]
        if not Topic.objects.filter(slug=slug).exists():
            moved = get_moved_topic(slug=slug)
            if moved is not None:
                path = reverse("blog:topic_feed", args=[moved.slug])
                return moved_permanently(request, path)
        return super().__call__(request, *args, **kwargs)

    def get_object(self, request: HttpRequest, slug: str) -> Topic:
        return get_object_or_404(list_topics(), slug=slug)

    def title(self, topic: Topic) -> str:
        return f"{drop_hidden_letters(topic.name)} · {NAME} · {SITE_NAME}"

    def description(self, topic: Topic) -> str:
        return drop_hidden_letters(topic.search_description) or FRONT_DESCRIPTION


def _enclose(picture: SharePicture) -> Enclosure | None:
    """Return a picture for a feed, or None while its file cannot be read."""
    try:
        length = str(picture.image.size)
    except OSError:
        return None
    url = absolute_url(picture.image.url)
    return Enclosure(url=url, length=length, mime_type="image/jpeg")
