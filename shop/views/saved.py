from django.http import HttpRequest, HttpResponse

from catalog.models import Product
from catalog.selectors import list_products
from common.htmx import render_page, wants_fragment
from suppliers.selectors import annotate_sold_out

SAVED_LIMIT = 50
VIEWED_LIMIT = 12


def saved(request: HttpRequest) -> HttpResponse:
    """Render the visitor's saved and recently viewed products.

    Both lists are stored in the browser, so the full page is rendered without them and
    htmx requests the "lists" fragment with ?saved= and ?viewed=, comma-separated
    product ids, most recent first. Unpublished products are omitted, and saved ones
    are not repeated under viewed.
    """
    context: dict[str, object] = {"is_loaded": wants_fragment(request)}
    if context["is_loaded"]:
        saved_ids = _ids(request.GET.get("saved", ""), limit=SAVED_LIMIT)
        viewed_ids = [
            pk
            for pk in _ids(request.GET.get("viewed", ""), limit=VIEWED_LIMIT)
            if pk not in saved_ids
        ]
        products = annotate_sold_out(
            products=list_products(with_adult=True).filter(
                pk__in=[*saved_ids, *viewed_ids]
            )
        ).in_bulk()
        context["saved"] = _in_order(products, ids=saved_ids)
        context["saved_missing"] = [pk for pk in saved_ids if pk not in products]
        context["viewed"] = _in_order(products, ids=viewed_ids)
    return render_page(request, "shop/pages/saved.html", context, partial="lists")


def _ids(value: str, *, limit: int) -> list[int]:
    """Return up to limit distinct product ids from a comma-separated list."""
    ids: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if part.isdecimal() and int(part) not in ids:
            ids.append(int(part))
    return ids[:limit]


def _in_order(products: dict[int, Product], *, ids: list[int]) -> list[Product]:
    """Return the products found for ids, in the order of ids."""
    return [products[pk] for pk in ids if pk in products]
