from collections.abc import Sequence

from django.urls import reverse
from django.utils.safestring import SafeString

from blog.copy import NAME
from common.seo import SITE_NAME, absolute_url, breadcrumbs, structured_data
from content.models import Post, Topic


def list_data(*, topic: Topic | None = None) -> SafeString:
    """Return the place of the front page or of a topic in the shop as JSON."""
    crumbs = [(NAME, reverse("blog:index"))]
    if topic is not None:
        crumbs.append((topic.name, reverse("blog:topic", args=[topic.slug])))
    return structured_data(breadcrumbs(crumbs=crumbs))


def story_data(*, post: Post, pictures: Sequence[str]) -> SafeString:
    """Return a story as schema.org BlogPosting JSON, with its place in the shop.

    Its second date moves only when something changed that a reader should know.

    Args:
        pictures: Addresses of its pictures, the widest shape first.
    """
    topic = post.topic
    if post.published_at is None or topic is None:
        return SafeString("")
    path = reverse("blog:post", args=[post.slug])
    data = {
        "@type": "BlogPosting",
        "@id": absolute_url(f"{path}#story"),
        "mainEntityOfPage": absolute_url(path),
        "headline": post.title,
        "description": post.search_description or post.standfirst,
        "articleSection": topic.name,
        "inLanguage": "en",
        "datePublished": post.published_at.isoformat(),
        "dateModified": (post.updated_at or post.published_at).isoformat(),
        "author": {
            "@type": "Organization",
            "@id": absolute_url("/#store"),
            "name": SITE_NAME,
            "url": absolute_url(reverse("blog:how")),
        },
        "publisher": {
            "@type": "Organization",
            "@id": absolute_url("/#store"),
            "name": SITE_NAME,
            "url": absolute_url(reverse("shop:home")),
        },
    }
    if pictures:
        data["image"] = list(pictures)
    trail = breadcrumbs(
        crumbs=[
            (NAME, reverse("blog:index")),
            (topic.name, reverse("blog:topic", args=[topic.slug])),
            (post.title, path),
        ]
    )
    return structured_data({"@graph": [data, trail]})
