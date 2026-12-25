import logging

from django.db import transaction

from content.models import JournalRedirect, Post, Topic

logger = logging.getLogger(__name__)


def remember_post_slug(*, post: Post, old_slug: str) -> None:
    """Redirect the previous address of a story to the story.

    Args:
        post: Story with its new slug saved.
        old_slug: Previous slug; ignored when empty or unchanged.
    """
    _remember(field="post", row=post, old_slug=old_slug)


def remember_topic_slug(*, topic: Topic, old_slug: str) -> None:
    """Redirect the previous address of a topic to the topic.

    Args:
        topic: Topic with its new slug saved.
        old_slug: Previous slug; ignored when empty or unchanged.
    """
    _remember(field="topic", row=topic, old_slug=old_slug)


def _remember(*, field: str, row: Post | Topic, old_slug: str) -> None:
    """Redirect old_slug to a story or a topic; drop any redirect from its new slug."""
    redirects = JournalRedirect.objects.filter(**{f"{field}__isnull": False})
    with transaction.atomic():
        redirects.filter(old_slug=row.slug).delete()
        if not old_slug or old_slug == row.slug:
            return
        redirects.filter(old_slug=old_slug).delete()
        JournalRedirect.objects.create(old_slug=old_slug, **{field: row})
    logger.info("Address of %s %s changed, old one redirected", field, row.pk)
