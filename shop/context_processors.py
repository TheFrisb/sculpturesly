from django.db.models import QuerySet
from django.http import HttpRequest

from catalog.models import Category


def categories(request: HttpRequest) -> dict[str, QuerySet[Category]]:
    """Expose the active top-level categories to every template as categories.

    The queryset is lazy, so a page that never iterates it runs no query.
    """
    return {"categories": Category.objects.filter(parent=None, is_active=True)}
