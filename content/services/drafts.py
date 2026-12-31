import logging
import re
import uuid
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from content.documents import check_story, empty_story
from content.exceptions import StoryChangedElsewhereError
from content.models import Post, PostDraft, PostVersion
from content.selectors import get_public_copy, get_working_copy

logger = logging.getLogger(__name__)

KEPT_VERSIONS = 20
KEPT_SHOWN = 2
UNWRITTEN_FOR = timedelta(days=30)
UNNAMED = re.compile(r"draft-[0-9a-f]{32}")


def start_story(**values: Any) -> Post:
    """Create an empty draft, so that everything written in it has a place to go.

    It has no address yet: that comes from its title when it goes public.

    Args:
        **values: Fields of the working copy that are filled already.
    """
    with transaction.atomic():
        post = Post.objects.create(
            title=values.get("title", ""), slug=f"draft-{uuid.uuid4().hex}"
        )
        if values:
            data = empty_story(**values)
            check_story(data=data)
            PostDraft.objects.create(post=post, data=data)
    logger.info("Story %s started", post.pk)
    return post


def save_draft(
    *,
    post: Post,
    data: dict[str, Any],
    version: int,
    window: str,
    is_chosen: bool = False,
) -> PostDraft:
    """Keep the working copy of a story, unless it was changed elsewhere meanwhile.

    The window that saved last may always save again, because the answer that held its
    new version can have been lost on the way.

    Args:
        version: The version of the story that the window has.
        window: What tells one open window from another.
        is_chosen: The writer has seen both texts and chose this one. The other is then
            kept as a version.

    Raises:
        BrokenStoryError: when data is not in the form of a story.
        StoryChangedElsewhereError: when another window saved since version.
    """
    check_story(data=data)
    with transaction.atomic():
        post = _lock(post)
        draft = PostDraft.objects.filter(post=post).first()
        if post.version != version and (draft is None or draft.window != window):
            if not is_chosen:
                raise StoryChangedElsewhereError
            _set_aside(post, get_working_copy(post=post))
        draft, _ = PostDraft.objects.update_or_create(
            post=post, defaults={"data": data, "window": window}
        )
        if post.published_at is None and post.title != data["title"]:
            post.title = data["title"]
        _count_change(post, "title")
    draft.post = post
    return draft


def set_text_aside(*, post: Post, data: dict[str, Any]) -> PostVersion | None:
    """Keep a text that was not chosen as a version of its story.

    Returns:
        The version, or None when the story has the same text already.

    Raises:
        BrokenStoryError: when data is not in the form of a story.
    """
    check_story(data=data)
    with transaction.atomic():
        return _set_aside(_lock(post), data)


def discard_changes(*, post: Post, version: int) -> Post:
    """Return to the text that readers see. The changes stay as a version.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
    """
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        draft = PostDraft.objects.filter(post=post).first()
        if draft is not None:
            if draft.data != get_public_copy(post=post):
                _set_aside(post, draft.data)
            draft.delete()
        _count_change(post)
    logger.info("Changes of story %s set aside", post.pk)
    return post


def put_back_version(
    *, post: Post, old: PostVersion, version: int, window: str
) -> Post:
    """Make an old version the working copy. The text before stays as a version.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
    """
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        _set_aside(post, get_working_copy(post=post))
        PostDraft.objects.update_or_create(
            post=post, defaults={"data": old.data, "window": window}
        )
        _count_change(post)
    logger.info("Version %s of story %s put back", old.pk, post.pk)
    return post


def lock_story(*, post: Post, version: int) -> Post:
    """Hold a story until the transaction ends, and return it as it is now.

    Raises:
        StoryChangedElsewhereError: when the story was saved, published, taken offline
            or deleted since version.
    """
    post = _lock(post)
    if post.deleted_at is not None or post.version != version:
        raise StoryChangedElsewhereError
    return post


def trim_versions(*, post: Post) -> None:
    """Delete all but the newest KEPT_VERSIONS versions, and the last that readers got.

    Of those KEPT_SHOWN stay however old they are: the one that readers see, and the one
    before it, which undoing a publishing goes back to.
    """
    versions = post.versions.values_list("pk", flat=True)
    shown = versions.filter(published_at__isnull=False)
    kept = {*versions[:KEPT_VERSIONS], *shown[:KEPT_SHOWN]}
    post.versions.exclude(pk__in=kept).delete()


def delete_unwritten_stories() -> int:
    """Delete the drafts opened over UNWRITTEN_FOR ago and never written in."""
    rows = Post.objects.filter(
        Q(title="") & Q(published_at__isnull=True) & Q(draft__isnull=True),
        created_at__lt=timezone.now() - UNWRITTEN_FOR,
    )
    count, _ = rows.delete()
    return count


def _lock(post: Post) -> Post:
    return Post.objects.select_for_update(of=("self",)).get(pk=post.pk)


def _count_change(post: Post, *fields: str) -> None:
    """Save a locked story with its next version, which only ever goes up."""
    post.version += 1
    post.save(update_fields=["version", "last_updated_at", *fields])


def _set_aside(post: Post, data: dict[str, Any]) -> PostVersion | None:
    newest = post.versions.first()
    if newest is not None and newest.data == data:
        return None
    version = PostVersion.objects.create(post=post, data=data)
    trim_versions(post=post)
    return version
