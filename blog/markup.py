from collections.abc import Sequence
from typing import Any

from django.urls import reverse
from django.utils.safestring import SafeString

from blog.copy import FRONT_DESCRIPTION, NAME
from common.seo import (
    LANGUAGE,
    SITE_NAME,
    absolute_url,
    breadcrumbs,
    structured_data,
    web_page,
)
from content.models import Post, Topic


def list_data(*, topic: Topic | None = None) -> SafeString:
    """Return the Journal, or one of its topics, and its place in the shop as JSON."""
    crumbs = [(NAME, reverse("blog:index"))]
    if topic is None:
        page = _journal() | {
            "description": FRONT_DESCRIPTION,
            "inLanguage": LANGUAGE,
            "publisher": _shop(),
        }
    else:
        path = reverse("blog:topic", args=[topic.slug])
        crumbs.append((topic.name, path))
        page = web_page(kind="CollectionPage", name=topic.name, path=path) | {
            "isPartOf": _journal()
        }
    return structured_data({"@graph": [page, breadcrumbs(crumbs=crumbs)]})


def how_data(*, title: str) -> SafeString:
    """Return the place of the page about how the Journal is written as JSON."""
    crumbs = [(NAME, reverse("blog:index")), (title, reverse("blog:how"))]
    return structured_data(breadcrumbs(crumbs=crumbs))


def _journal() -> dict[str, Any]:
    """Return the Journal's Blog node by name and address."""
    url = absolute_url(reverse("blog:index"))
    return {"@type": "Blog", "@id": f"{url}#blog", "name": NAME, "url": url}


def _shop() -> dict[str, Any]:
    """Return the shop as the author and publisher of the Journal."""
    return {
        "@type": "Organization",
        "@id": absolute_url("/#store"),
        "name": SITE_NAME,
        "url": absolute_url(reverse("shop:home")),
    }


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
        "inLanguage": LANGUAGE,
        "datePublished": post.published_at.isoformat(),
        "dateModified": (post.updated_at or post.published_at).isoformat(),
        "isPartOf": _journal(),
        "author": _shop(),
        "publisher": _shop(),
        "publishingPrinciples": absolute_url(reverse("blog:how")),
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
