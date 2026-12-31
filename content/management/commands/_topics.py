import json
from pathlib import Path

from django.db import transaction

from common.slugs import find_by_slug, remember_slug
from content.models import Topic
from content.services import refresh_topics

TOPICS = Path(__file__).resolve().parents[2] / "seed" / "topics.json"
TEXTS = ("heading", "introduction", "search_title", "search_description")


def settle_topics() -> list[str]:
    """Give the Journal the topics of content/seed/topics.json.

    A missing topic is created. One from before topics had these texts, which has its
    address of today or a former one, takes everything from the file, and the former
    address leads to the new one. A topic whose texts somebody has written is left as
    it is.

    Returns:
        A sentence for each topic that was created or changed.
    """
    said = []
    with transaction.atomic():
        for order, row in enumerate(json.loads(TOPICS.read_text(encoding="utf-8"))):
            former = row.pop("former_slugs")
            values = row | {"sortable_order": order}
            name = row["name"]
            topic = find_by_slug(rows=Topic.objects.all(), slug=row["slug"])
            old = Topic.objects.filter(slug__in=former).first()
            if topic is None and old is None:
                Topic.objects.create(**values)
                said.append(f"The topic “{name}” is new.")
                continue
            if topic is not None and old is not None:
                said.append(
                    f"The topic “{old.name}” stays, because there is one at the "
                    f"address /blog/topic/{topic.slug}/ already."
                )
            topic = topic or old
            if topic is None or any(getattr(topic, field) for field in TEXTS):
                continue
            before, old_slug = topic.name, topic.slug
            for field, value in values.items():
                setattr(topic, field, value)
            topic.save()
            remember_slug(row=topic, old_slug=old_slug)
            said.append(_describe_change(before, old_slug, topic))
        refresh_topics()
    return said


def _describe_change(before: str, old_slug: str, topic: Topic) -> str:
    if before == topic.name:
        return f"The topic “{topic.name}” has its new texts."
    if old_slug == topic.slug:
        return f"The topic “{before}” is now “{topic.name}”, at the same address."
    return (
        f"The topic “{before}” is now “{topic.name}”. /blog/topic/{old_slug}/ leads to "
        f"/blog/topic/{topic.slug}/."
    )
