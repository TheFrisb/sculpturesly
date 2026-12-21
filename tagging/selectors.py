from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Count

from tagging.models import Tag

MODEL_KINDS = tuple(kind for kind in Tag.Kind if kind != Tag.Kind.NOTE)


@dataclass(frozen=True, slots=True)
class KindVocabulary:
    """The tags of one kind that products carry, most used first."""

    kind: str
    names: tuple[str, ...]


def get_tag_vocabulary(*, limit: int) -> list[KindVocabulary]:
    """Return the most used tags of each kind the model fills.

    Args:
        limit: The most names to return per kind.

    Returns:
        One entry per kind of MODEL_KINDS, in that order; a kind no product
        carries has no names.
    """
    rows = (
        Tag.objects.filter(kind__in=MODEL_KINDS)
        .annotate(uses=Count("product_tags"))
        .filter(uses__gt=0)
        .order_by("kind", "-uses", "name")
        .values_list("kind", "name")
    )
    names = defaultdict(list)
    for kind, name in rows:
        if len(names[kind]) < limit:
            names[kind].append(name)
    return [
        KindVocabulary(kind=kind.value, names=tuple(names[kind.value]))
        for kind in MODEL_KINDS
    ]
