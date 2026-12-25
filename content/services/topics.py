import logging
from collections import Counter

from content.models import Post, Topic
from content.selectors import public_condition

logger = logging.getLogger(__name__)

OPENS_AT = 5
CLOSES_BELOW = 3


def refresh_topics() -> None:
    """Let search engines list the topics that have enough stories of their own.

    A topic opens with OPENS_AT public stories and closes below CLOSES_BELOW. Between
    the two it stays as it is, so that its page does not come and go.
    """
    public = Post.objects.filter(public_condition())
    counts = Counter(public.values_list("topic", flat=True))
    for topic in Topic.objects.all():
        limit = CLOSES_BELOW if topic.is_listed else OPENS_AT
        is_listed = counts[topic.pk] >= limit
        if is_listed != topic.is_listed:
            Topic.objects.filter(pk=topic.pk).update(is_listed=is_listed)
            logger.info("Topic %s %s", topic.pk, "listed" if is_listed else "unlisted")
