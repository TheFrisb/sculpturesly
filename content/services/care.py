import logging

from django.db import transaction
from django.utils import timezone

from content.days import get_today
from content.exceptions import StoryNotPublicError
from content.models import Post, PostDraft, PostIssue
from content.selectors import get_public_copy, is_public
from content.services.drafts import lock_story

logger = logging.getLogger(__name__)

REPORT_TEXT = "A reader reported a mistake. The message is in your inbox."


def report_mistake(*, post: Post) -> PostIssue:
    """Note on a story that a reader reported a mistake in it.

    What the reader wrote stays in the email and is not repeated here.
    """
    issue, _ = PostIssue.objects.update_or_create(
        post=post,
        kind=PostIssue.Kind.REPORT,
        target="",
        defaults={
            "text": REPORT_TEXT,
            "created_at": timezone.now(),
            "settled_at": None,
        },
    )
    logger.info("Mistake reported in story %s", post.pk)
    return issue


def confirm_story(*, post: Post, version: int) -> Post:
    """Note that somebody read a public story again and that it is still right.

    Its facts count as checked today, and everything that asked for a look is settled.
    Nothing that readers see changes but the day its facts were checked. A window that
    still has the old days cannot save them over the new ones unnoticed.

    Args:
        version: The version of the story that the window shows.

    Raises:
        StoryChangedElsewhereError: when another window saved since version.
        StoryNotPublicError: when readers cannot see the story.
    """
    today = get_today()
    with transaction.atomic():
        post = lock_story(post=post, version=version)
        if not is_public(post=post):
            raise StoryNotPublicError
        shown = post.versions.filter(published_at__isnull=False).first()
        data = get_public_copy(post=post)
        if data["facts"]:
            data = {**data, "facts": _checked(data["facts"], str(today))}
            post.checked_on = today
            if shown is not None:
                shown.data = data
                shown.save(update_fields=["data"])
        draft = PostDraft.objects.filter(post=post).first()
        if draft is not None:
            known = {row["text"] for row in data["facts"]}
            draft.data["facts"] = [
                {**row, "checked_on": str(today)} if row["text"] in known else row
                for row in draft.data["facts"]
            ]
            draft.window = ""
            draft.save(update_fields=["data", "window"])
        post.version += 1
        post.save(update_fields=["checked_on", "version", "last_updated_at"])
        post.issues.filter(settled_at__isnull=True).update(settled_at=timezone.now())
    logger.info("Story %s confirmed", post.pk)
    return post


def _checked(facts: list[dict[str, str]], day: str) -> list[dict[str, str]]:
    return [{**row, "checked_on": day} for row in facts]
