import logging
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from catalog.models import Category, Collection, Product
from common.slugs import remember_slug
from common.tasks import enqueue_on_commit
from content import tasks
from content.documents import (
    get_attr,
    get_plain_text,
    keep_anchors,
    walk,
)
from content.exceptions import (
    NothingToUndoError,
    PublishTimePassedError,
    StoryChangedElsewhereError,
    StoryHasItsDateError,
    StoryIsPublicError,
    StoryNotPublicError,
    StoryNotReadyError,
)
from content.files import delete_files
from content.models import (
    Post,
    PostDraft,
    PostPage,
    PostPhoto,
    PostVersion,
    Topic,
)
from content.prose import drop_hidden_letters, reading_minutes
from content.selectors import (
    can_undo,
    get_named_pieces,
    get_public_copy,
    get_working_copy,
    is_public,
    is_scheduled,
    list_chosen_pages,
    list_facts,
    list_problems,
    propose_address,
)
from content.services.drafts import UNNAMED, lock_story, trim_versions
from content.services.photos import delete_unused_photos, list_named_photos
from content.services.topics import refresh_topics

logger = logging.getLogger(__name__)

DELETED_FOR = timedelta(days=30)
COPIED_FIELDS = (
    "sources",
    "opening",
    "cut",
    "photo_alt",
    "photo_line",
    "search_title",
    "search_description",
    "short_name",
    "fact",
    "question",
)


def publish_story(
    *,
    post: Post,
    version: int,
    publish_at: datetime | None = None,
    update_note: str = "",
) -> Post:
    """Give readers the working copy of a story, now or on a day.

    A public story keeps its place and its date. One that was offline comes back at its
    address with the date it had. An address that the story had before leads to the new
    one, also after a publishing that was undone.

    Args:
        version: The version of the story that the window shows.
        publish_at: When a story that readers never saw goes public; None for now.
        update_note: What has changed that a reader should know. It gives the story a
            second date; empty leaves the date as it is.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
        StoryNotReadyError: when something is missing; it holds every problem.
        PublishTimePassedError: when publish_at is over.
        StoryHasItsDateError: when publish_at is given and readers saw the story before.
    """
    now = timezone.now()
    if publish_at is not None and publish_at <= now:
        raise PublishTimePassedError
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        was_seen = post.published_at is not None and post.published_at <= now
        if was_seen and publish_at is not None:
            raise StoryHasItsDateError
        data = get_working_copy(post=post)
        problems = list_problems(data=data, post=post)
        if problems:
            raise StoryNotReadyError(problems=problems)
        is_unseen = UNNAMED.fullmatch(post.slug) or is_scheduled(post=post)
        old_slug = "" if is_unseen else post.slug
        was_offline_at = post.offline_at
        if not was_seen:
            post.versions.update(published_at=None)
            post.published_at = publish_at or now
        elif not post.versions.filter(published_at__isnull=False).exists():
            _keep_first_version(post)
        if was_seen and update_note.strip():
            post.updated_at = now
            post.update_note = update_note.strip()
        post.offline_at = None
        data = {
            **data,
            "body": keep_anchors(document=data["body"]),
            "slug": data["slug"] or propose_address(title=data["title"], post=post),
        }
        _show(post, data, changed_at=max(now, post.published_at or now))
        remember_slug(row=post, old_slug=old_slug)
        PostVersion.objects.create(
            post=post,
            data=data,
            published_at=max(now, post.published_at or now),
            updated_at=post.updated_at,
            update_note=post.update_note,
            was_offline_at=was_offline_at,
        )
        PostDraft.objects.filter(post=post).delete()
        trim_versions(post=post)
        refresh_topics()
        _queue_pictures(post)
    logger.info("Story %s published for %s", post.pk, post.published_at)
    return post


def undo_publishing(*, post: Post, version: int, window: str) -> Post:
    """Take the last publishing back. Its text becomes the working copy again.

    A story that was public before goes back to the version from before, one that was
    offline is offline again, and a new one is a draft again. A story that waits for its
    day comes off the schedule. Words written since the publishing stay the working
    copy, and the text taken back stays as a version in any case.

    Args:
        version: The version of the story that the window shows.
        window: The window that asks. From now on only this one may go on saving with
            the version it has.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
        NothingToUndoError: when readers have had the text for longer than an hour, or
            do not see the story.
    """
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        shown = list(post.versions.filter(published_at__isnull=False)[:2])
        if not can_undo(post=post, shown=shown):
            raise NothingToUndoError
        newest, before = shown[0], shown[1] if len(shown) > 1 else None
        PostDraft.objects.get_or_create(post=post, defaults={"data": newest.data})
        _hand_over_draft(post, window)
        if before is None:
            post.published_at = None
            post.version += 1
            post.save(update_fields=["published_at", "version", "last_updated_at"])
        else:
            old_slug = post.slug
            post.updated_at = before.updated_at
            post.update_note = before.update_note
            post.offline_at = newest.was_offline_at
            _show(post, before.data, changed_at=timezone.now())
            remember_slug(row=post, old_slug=old_slug)
            _queue_pictures(post)
        newest.published_at = newest.was_offline_at = None
        newest.save(update_fields=["published_at", "was_offline_at"])
        refresh_topics()
    logger.info("Publishing of story %s undone", post.pk)
    return post


def take_offline(
    *, post: Post, version: int, replaced_by: Post | None = None, window: str = ""
) -> Post:
    """Hide a public story from readers. Its text stays as a draft.

    Args:
        version: The version of the story that the window shows.
        replaced_by: The story that its address leads to from now on; without one the
            address says that the story is gone.
        window: The window that asks. From now on only this one may go on saving with
            the version it has.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
        StoryNotPublicError: when readers cannot see the story.
    """
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        if not is_public(post=post):
            raise StoryNotPublicError
        PostDraft.objects.get_or_create(
            post=post, defaults={"data": get_public_copy(post=post)}
        )
        _hand_over_draft(post, window)
        post.offline_at = timezone.now()
        post.replaced_by = replaced_by if replaced_by != post else None
        post.version += 1
        post.save(
            update_fields=["offline_at", "replaced_by", "version", "last_updated_at"]
        )
        refresh_topics()
    logger.info("Story %s taken offline", post.pk)
    return post


def delete_story(*, post: Post, version: int) -> Post:
    """Put a draft among the deleted stories, where it stays for DELETED_FOR.

    Args:
        version: The version of the story that the window shows.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
        StoryIsPublicError: when readers see the story or will on its day.
    """
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        if is_public(post=post) or is_scheduled(post=post):
            raise StoryIsPublicError
        post.deleted_at = timezone.now()
        post.save(update_fields=["deleted_at", "last_updated_at"])
    logger.info("Story %s deleted", post.pk)
    return post


def restore_story(*, post: Post, version: int | None = None) -> Post:
    """Bring a deleted story back as the draft it was.

    Args:
        version: The version of the story that the window shows; None from the list of
            stories, which shows no text.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
    """
    with transaction.atomic():
        post = Post.objects.select_for_update(of=("self",)).get(pk=post.pk)
        if version not in (None, post.version):
            raise StoryChangedElsewhereError
        post.deleted_at = None
        post.save(update_fields=["deleted_at", "last_updated_at"])
    logger.info("Story %s restored", post.pk)
    return post


def purge_deleted_stories() -> int:
    """Delete for good what has been among the deleted stories for DELETED_FOR.

    Addresses that led to another story keep leading there. The photos that no other
    story names go as well.
    """
    count = 0
    old = Post.objects.filter(deleted_at__lt=timezone.now() - DELETED_FOR)
    for pk in list(old.values_list("pk", flat=True)):
        with transaction.atomic():
            post = old.select_for_update(of=("self",)).filter(pk=pk).first()
            if post is None:
                continue
            _purge(post)
        count += 1
    if count:
        logger.info("%s deleted stories purged", count)
    return count


def _hand_over_draft(post: Post, window: str) -> None:
    """Let one window alone save on without knowing the new version of the story."""
    PostDraft.objects.filter(post=post).update(window=window)


def _purge(post: Post) -> None:
    """Delete a story with its files, and have its addresses lead where it led."""
    heir = post.replaced_by
    if heir is not None:
        post.old_slugs.update(post=heir)
        remember_slug(row=heir, old_slug=post.slug)
        followers = Post.objects.filter(replaced_by=post).exclude(pk=heir.pk)
        followers.update(replaced_by=heir)
    photos = list_named_photos(post=post)
    delete_files(names=[row.image.name for row in post.share_pictures.all()])
    post.delete()
    delete_unused_photos(ids=photos)


def _keep_first_version(post: Post) -> None:
    """Make a version of a public story from before versions, for going back to it."""
    PostVersion.objects.create(
        post=post,
        data=get_public_copy(post=post),
        published_at=post.published_at,
        updated_at=post.updated_at,
        update_note=post.update_note,
    )


def fill_post(*, post: Post, data: dict[str, Any]) -> Post:
    """Copy a text into the fields that the pages read, without saving the story.

    The preview shows a working copy this way, as it would look once it is public.
    """
    body = data["body"]
    for name in COPIED_FIELDS:
        value = data[name]
        setattr(post, name, value.strip() if isinstance(value, str) else value)
    post.title = " ".join(drop_hidden_letters(data["title"]).split())
    post.standfirst = drop_hidden_letters(data["standfirst"])
    post.slug = data["slug"] or post.slug
    post.topic_id = _kept(Topic, data["topic"])
    post.piece_id = _kept(Product, data["piece"])
    post.photo_id = _kept(PostPhoto, data["photo"])
    post.body = body
    post.body_text = get_plain_text(document=body)
    post.reading_minutes = reading_minutes(f"{post.standfirst} {post.body_text}")
    return post


def _show(post: Post, data: dict[str, Any], *, changed_at: datetime) -> None:
    """Save a text into the fields that the pages read.

    A text whose topic was deleted since stays in the topic that the story has.
    """
    topic = post.topic_id
    fill_post(post=post, data=data)
    post.topic_id = post.topic_id or topic
    post.checked_on = min(
        (fact.checked_on for fact in list_facts(data=data) if fact.checked_on),
        default=None,
    )
    post.changed_at = changed_at
    post.version += 1
    post.save()
    post.products.set(Product.objects.filter(pk__in=get_named_pieces(data=data)))
    _set_pages(post, data)
    _keep_descriptions(data)


def _kept(model: type[Product | PostPhoto | Topic], pk: int | None) -> int | None:
    """Return the id of a row that still exists, or None."""
    return pk if pk and model.objects.filter(pk=pk).exists() else None


def _set_pages(post: Post, data: dict[str, Any]) -> None:
    pages = [page for page in list_chosen_pages(data=data) if page.is_about]
    models = {"category": Category, "collection": Collection}
    kept = {
        kind: set(
            model.objects.filter(
                pk__in=[page.pk for page in pages if page.kind == kind]
            ).values_list("pk", flat=True)
        )
        for kind, model in models.items()
    }
    PostPage.objects.filter(post=post).delete()
    PostPage.objects.bulk_create(
        PostPage(
            post=post,
            sortable_order=order,
            is_on_pieces=page.is_on_pieces,
            **{f"{page.kind}_id": page.pk},
        )
        for order, page in enumerate(pages)
        if page.pk in kept[page.kind]
    )


def _keep_descriptions(data: dict[str, Any]) -> None:
    """Remember what each photo shows, for the next story that uses it."""
    described = {data["photo"]: data["photo_alt"]}
    for node in walk(data["body"]):
        if node["type"] == "photo":
            described[get_attr(node, "photo")] = get_attr(node, "alt")
    for pk, alt in described.items():
        if pk and alt:
            PostPhoto.objects.filter(pk=pk).update(alt=alt)


def _queue_pictures(post: Post) -> None:
    """Have the pictures of a public story made that depend on what stands in it."""
    if post.offline_at is not None:
        return
    is_cut = post.opening == Post.Opening.PIECE and post.cut != Post.Cut.PHOTO
    if is_cut and post.piece_id:
        enqueue_on_commit(tasks.cut_piece_task, product_id=post.piece_id, cut=post.cut)
    enqueue_on_commit(tasks.make_share_pictures_task, post_id=post.pk)
