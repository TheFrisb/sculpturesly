import logging
from collections.abc import Sequence
from typing import Any

from django.core.exceptions import FieldDoesNotExist
from django.db import transaction
from django.db.models import ManyToOneRel, Model, QuerySet

RELATION = "old_slugs"

logger = logging.getLogger(__name__)


def list_redirects(*, model: type[Model]) -> QuerySet[Any]:
    """Return the redirects from the former slugs of one kind of page.

    Args:
        model: Model that a SlugRedirectModel points at with related_name="old_slugs".

    Raises:
        FieldDoesNotExist: when none does.
    """
    table, target = _get_target(model)
    return table._default_manager.filter(**{f"{target}__isnull": False})


def find_moved[T: Model](*, rows: QuerySet[T], slug: str) -> T | None:
    """Return the row that had a slug before, or None.

    A redirect points at the row and not at another slug, so the row comes with its
    slug of today, however often that changed.

    Args:
        rows: Where to look, such as the published ones only. A model whose slugs are
            not remembered has none.
    """
    if not _is_remembered(rows.model):
        return None
    return rows.filter(**{f"{RELATION}__old_slug": slug}).first()


def find_by_slug[T: Model](*, rows: QuerySet[T], slug: str) -> T | None:
    """Return the row that has a slug, or else the one that had it before."""
    return rows.filter(slug=slug).first() or find_moved(rows=rows, slug=slug)


def get_present_slugs(*, model: type[Model], slugs: Sequence[str]) -> list[str]:
    """Return slugs with each former one replaced by the slug its page has today.

    Raises:
        FieldDoesNotExist: as list_redirects does.
    """
    _, target = _get_target(model)
    moved = dict(
        list_redirects(model=model)
        .filter(old_slug__in=slugs)
        .values_list("old_slug", f"{target}__slug")
    )
    return list(dict.fromkeys(moved.get(slug, slug) for slug in slugs))


def remember_slug(*, row: Any, old_slug: str) -> None:
    """Redirect the previous slug of a row to the row.

    A redirect from its present slug is dropped, so a slug that comes back opens its
    page again.

    Args:
        row: Row with its new slug saved.
        old_slug: Previous slug; empty for a new row, and ignored when unchanged.

    Raises:
        FieldDoesNotExist: as list_redirects does.
    """
    redirects = list_redirects(model=type(row))
    _, target = _get_target(type(row))
    with transaction.atomic():
        redirects.filter(old_slug=row.slug).delete()
        if not old_slug or old_slug == row.slug:
            return
        redirects.update_or_create(old_slug=old_slug, defaults={target: row})
    logger.info("Slug of %s %s changed, old one redirected", target, row.pk)


def _get_target(model: type[Model]) -> tuple[type[Model], str]:
    """Return the redirect table of a model and its foreign key to the model."""
    relation = model._meta.get_field(RELATION)
    if not isinstance(relation, ManyToOneRel):
        raise FieldDoesNotExist(f"{model.__name__}.{RELATION} is not a redirect.")
    return relation.related_model, relation.field.name


def _is_remembered(model: type[Model]) -> bool:
    """Return whether a redirect table points at a model."""
    try:
        _get_target(model)
    except FieldDoesNotExist:
        return False
    return True
