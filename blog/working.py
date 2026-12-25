"""What the writing screen knows of a story besides its text: its state and checks."""

import hashlib
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from blog.cards import get_named_cards
from catalog.models import AttributeValue
from catalog.selectors import MATERIAL_SLUG
from content.documents import get_plain_text
from content.models import Post, PostDraft, PostPhoto, PostVersion, Topic
from content.prose import first_sentences, reading_minutes, to_plain
from content.selectors import (
    ChosenPage,
    Holds,
    StoryState,
    can_undo,
    get_named_pieces,
    get_public_copy,
    is_public,
    list_advice,
    list_chosen_pages,
    list_facts,
    list_posts_with_photo,
    list_problems,
    propose_address,
    public_condition,
    read_state,
)
from discovery.selectors import LINE_LETTERS, count_reach

REACH_LASTS = 60 * 60


def get_state(*, post: Post) -> dict[str, Any]:
    """Return everything that the writing screen opens with, but for the CSRF token.

    Args:
        post: The story, read before its text, so that a save meanwhile shows as a
            conflict and is never written over.
    """
    draft = PostDraft.objects.filter(post=post).first()
    data = draft.data if draft else get_public_copy(post=post)
    versions = list(post.versions.defer("data"))
    return {
        "id": post.pk,
        "version": post.version,
        "data": data,
        "state": describe_state(post=post, draft=draft, versions=versions),
        "cards": get_named_cards(data=data),
        "review": get_review(post=post, data=data),
        "topics": list(Topic.objects.values("id", "name", "slug", "colour", "heading")),
        "materials": list(
            AttributeValue.objects.filter(attribute__slug=MATERIAL_SLUG).values(
                "id", "name"
            )
        ),
        "versions": _list_versions(post, versions),
        "issues": list(
            post.issues.filter(settled_at__isnull=True).values(
                "id", "kind", "text", "block", "created_at"
            )
        ),
        "scheduled": list(
            Post.objects.filter(
                published_at__gt=timezone.now(),
                offline_at__isnull=True,
                deleted_at__isnull=True,
            )
            .exclude(pk=post.pk)
            .order_by("published_at", "pk")
            .values("id", "title", "published_at")
        ),
        "linked_from": _count_linking(post),
        "urls": _list_urls(post),
    }


def get_text_state(*, post: Post, draft: PostDraft) -> dict[str, Any]:
    """Return what a window learns from its save: who sees what, and what is missing."""
    return {
        "version": post.version,
        "saved_at": draft.saved_at,
        "state": describe_state(
            post=post, draft=draft, versions=list(post.versions.defer("data"))
        ),
        "review": get_review(post=post, data=draft.data),
        "cards": get_named_cards(data=draft.data),
    }


def list_stories_with_photo(*, photo: PostPhoto) -> list[dict[str, Any]]:
    """Return the id and title of each story that shows a photo, or will."""
    posts = list_posts_with_photo(photo=photo).filter(deleted_at__isnull=True)
    return list(posts.order_by("-pk").values("id", "title"))


def describe_state(
    *, post: Post, draft: PostDraft | None, versions: list[PostVersion]
) -> dict[str, Any]:
    """Return who can see a story, since when, and what waits beside it.

    Args:
        versions: All versions of the story, the newest first.
    """
    state = read_state(post=post)
    shown = [version for version in versions if version.published_at is not None]
    is_shown = state in {StoryState.SCHEDULED, StoryState.PUBLIC}
    return {
        "kind": state,
        "published_at": post.published_at,
        "updated_at": post.updated_at,
        "update_note": post.update_note,
        "offline_at": post.offline_at,
        "deleted_at": post.deleted_at,
        "saved_at": draft.saved_at if draft else None,
        "has_changes": is_shown and draft is not None,
        "public_version_at": _read_public_day(post, shown)
        if state == StoryState.PUBLIC
        else None,
        "path": reverse("blog:post", args=[post.slug]) if post.published_at else "",
        "can_undo": can_undo(post=post, shown=shown),
    }


def get_review(*, post: Post, data: dict[str, Any]) -> dict[str, Any]:
    """Return what a working copy still lacks, and what it will be once it is public."""
    words = f"{data['standfirst']} {get_plain_text(document=data['body'])}"
    pages = list_chosen_pages(data=data)
    return {
        "words": len(words.split()),
        "minutes": reading_minutes(words),
        "problems": [asdict(row) for row in list_problems(data=data, post=post)],
        "advice": [asdict(row) for row in list_advice(data=data)],
        "facts": [
            {**asdict(fact), "is_checked": fact.is_checked}
            for fact in list_facts(data=data)
        ],
        "pages": [
            {
                "kind": page.kind,
                "id": page.pk,
                "is_about": page.is_about,
                "is_on_pieces": page.is_on_pieces,
                "is_linked": page.is_linked,
            }
            for page in pages
        ],
        "reach": _count_reach(data, pages),
        "address": _read_address(post, data),
        "line": first_sentences(to_plain(data["standfirst"]), limit=LINE_LETTERS),
    }


def _count_linking(post: Post) -> int:
    """Return how many public stories link to a story."""
    path = (
        '$.**.marks[*] ? (@.type == "link" && @.attrs.kind == "story" '
        f"&& @.attrs.id == {post.pk:d})"
    )
    linking = Post.objects.filter(public_condition(), Holds("body", path))
    return linking.exclude(pk=post.pk).count()


def _count_reach(data: dict[str, Any], pages: Iterable[ChosenPage]) -> int:
    """Return how many pieces could show a story, as counted within the hour.

    Without a place beside a piece and a question none does. Counting takes far longer
    than all the rest of a save, and its answer changes only when the stock does, or
    the pages and the pieces of the story.
    """
    keys = sorted(
        (page.kind, page.pk) for page in pages if page.is_about and page.is_on_pieces
    )
    pieces = sorted(get_named_pieces(data=data))
    if not (data["fact"] and data["question"].strip() and (keys or pieces)):
        return 0
    asked = repr((keys, pieces)).encode()
    name = f"journal-reach-{hashlib.sha256(asked).hexdigest()}"
    reach = cache.get(name)
    if reach is None:
        reach = count_reach(keys=keys, pieces=pieces)
        cache.set(name, reach, REACH_LASTS)
    return reach


def _read_address(post: Post, data: dict[str, Any]) -> str:
    """Return the address that a story has or will get, "" when its title has none."""
    return data["slug"] or propose_address(title=data["title"], post=post)


def _read_public_day(post: Post, shown: list[PostVersion]) -> Any:
    """Return when readers got the text that they see."""
    if shown:
        return shown[0].published_at
    return post.changed_at or post.published_at


def _list_versions(post: Post, versions: list[PostVersion]) -> list[dict[str, Any]]:
    public = None
    if is_public(post=post):
        public = next((row.pk for row in versions if row.published_at), None)
    return [
        {
            "id": row.pk,
            "created_at": row.created_at,
            "published_at": row.published_at,
            "is_public_now": row.pk == public,
            "update_note": row.update_note,
        }
        for row in versions
    ]


def _list_urls(post: Post) -> dict[str, str]:
    sign_in = reverse("admin:login")
    back = urlencode({"next": reverse("admin:content_post_signed_in")})
    return {
        "list": reverse("admin:content_post_changelist"),
        "search": reverse("blog:write_search"),
        "row": reverse("blog:write_row"),
        "cutout": reverse("blog:write_cutout"),
        "photos": reverse("blog:write_photos"),
        "preview": reverse("blog:preview", args=[post.pk]),
        "sign_in": f"{sign_in}?{back}",
        "export": reverse("admin:content_post_file", args=[post.pk]),
    }
