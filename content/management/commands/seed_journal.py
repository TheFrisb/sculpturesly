import json
from base64 import b64encode
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from content.documents import Node, get_attr
from content.exceptions import StoryNotReadyError
from content.management.commands._topics import settle_topics
from content.models import Post, PostDraft
from content.selectors import get_working_copy, is_address_taken, list_problems
from content.services import bring_in_draft, publish_story, save_draft
from discovery.services import prepare_crowds, prepare_rows

SEED = Path(__file__).resolve().parents[2] / "seed"
WINDOW = "seed_journal"
STORIES = {
    "a-desk-needs-one-good-object": 51,
    "the-colour-inside-murano-glass": 44,
    "diana-goddess-of-the-hunt": 37,
    "how-to-read-a-tiffany-lamp": 30,
    "wax-twice-a-year": 23,
    "the-hallway-table-solved": 17,
    "a-heron-for-the-pond": 11,
    "why-patina-is-never-just-brown": 6,
    "how-a-bronze-is-cast": 2,
}


class Command(BaseCommand):
    help = (
        "Create the Journal's topics and sample stories from content/seed. Each story "
        "is a draft file that is brought in and published, as a person would do it, "
        "and dated some days back. What the shop does not have is left out of it. A "
        "story whose address is in use already is not created. Cutting out the pieces "
        "that stand on the pages can take some minutes."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        for line in settle_topics():
            self.stdout.write(line)
        lacking: list[str] = []
        missing = [slug for slug in STORIES if not _is_there(slug)]
        for slug in missing:
            with transaction.atomic():
                post = bring_in_draft(file=_read_draft(slug))
                lacking += _leave_out_gaps(post)
                self._publish(post, slug=slug)
        if not missing:
            self.stdout.write("Every sample story is there already.")
        count = prepare_rows() + prepare_crowds() if missing else 0
        if count:
            self.stdout.write(f"{count} pieces cut out to stand on the pages.")
        if lacking:
            self._warn(f"Left out: {' '.join(dict.fromkeys(lacking))}")

    def _publish(self, post: Post, *, slug: str) -> None:
        """Make a sample public since some days ago, or say why it stays a draft."""
        version = Post.objects.values_list("version", flat=True).get(pk=post.pk)
        try:
            post = publish_story(post=post, version=version)
        except StoryNotReadyError as error:
            reasons = " ".join(problem.text for problem in error.problems)
            self._warn(f"“{post.title}” stays a draft. {reasons}")
            return
        when = timezone.now() - timedelta(days=STORIES[slug])
        Post.objects.filter(pk=post.pk).update(published_at=when, changed_at=when)
        post.versions.update(published_at=when)
        self.stdout.write(self.style.SUCCESS(f"Created: {post.title}, /blog/{slug}/"))

    def _warn(self, line: str) -> None:
        self.stdout.write(self.style.WARNING(line))


def _is_there(slug: str) -> bool:
    """Return whether a story has the address of a sample, had it or plans it."""
    return (
        is_address_taken(slug=slug, post=Post())
        or PostDraft.objects.filter(data__slug=slug).exists()
    )


def _read_draft(slug: str) -> ContentFile:
    """Return the draft file of a sample with its photos, which lie beside it."""
    draft = json.loads((SEED / "journal" / f"{slug}.json").read_text(encoding="utf-8"))
    for photo in draft["photos"].values():
        photo["data"] = b64encode((SEED / photo["file"]).read_bytes()).decode()
    return ContentFile(json.dumps(draft).encode())


def _leave_out_gaps(post: Post) -> list[str]:
    """Take out of a draft what the shop does not have.

    Returns:
        A sentence for each thing that is missing.
    """
    data = get_working_copy(post=post)
    parts = data["body"]["content"]
    data["body"]["content"] = [
        part for part in parts if part["type"] != "gap" and not _is_empty_row(part)
    ]
    lacking = [get_attr(part, "text") for part in parts if part["type"] == "gap"]
    codes = {problem.code for problem in list_problems(data=data, post=post)}
    if "no_piece" in codes:
        data["opening"] = Post.Opening.PHOTO.value
        lacking.append(f"“{post.title}” opens with a photo in place of its piece.")
    save_draft(post=post, data=data, version=post.version, window=WINDOW)
    return lacking


def _is_empty_row(part: Node) -> bool:
    """Return whether a part is a row of pieces that nothing would fill."""
    return part["type"] == "pieceRow" and not (
        get_attr(part, "ids") or get_attr(part, "page_id")
    )
