import re
from collections import Counter
from collections.abc import Mapping

from django.db.models import Max, Min, Sum
from django.db.models.functions import Greatest
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from catalog.models import Product, ProductVariant

GARDEN_SKUS = [
    "TBB-89",
    "NH-68",
    "TBA-143",
    "GD-3",
    "TBB-148",
    "MB-107",
    "TBA-288",
    "RW-14",
    "TBF-38",
    "XX-74",
    "NH-40",
    "TBB-139",
    "TZ-38",
    "UP-69",
    "TBD-52",
    "MB-133",
    "TBF-36",
    "XZ-54",
    "MB-116",
    "DZ-207",
    "NH-71",
    "TBA-43",
    "MB-139",
    "RC-6",
    "TBB-187",
    "RW-54",
    "TE-526",
    "XW-51",
    "MB-5",
    "GD-5",
    "DSTZ-41",
    "XZ-41",
    "CW-111",
    "XL-103",
    "NH-67",
    "TZ-61",
    "TBD-28",
    "TBA-220",
    "TBA-85",
    "TBA-141",
]
MATERIALS = {
    "Bronze": ("bronze",),
    "Cast iron": ("cast iron",),
    "Iron": ("iron",),
    "Marble": ("marble",),
    "MGO": ("mgo",),
    "Resin": ("resin",),
}
SUBJECTS = {
    "Figures": ("women", "woman", "children", "boy", "putto", "figural", "neptune"),
    "Birds": ("heron", "pelican", "rooster", " hen ", "peacock"),
    "Animals": ("frog", "monkey", "griffin", "dragon", "marlin", "horses"),
}
FACETS = [
    {
        "key": "material",
        "label": "Material",
        "kind": "value",
        "options": [(material, material) for material in MATERIALS],
    },
    {
        "key": "subject",
        "label": "Subject",
        "kind": "value",
        "options": [(subject, subject) for subject in SUBJECTS],
    },
    {
        "key": "size",
        "label": "Size",
        "kind": "range",
        "options": [
            ("0-40", "Under 40 cm"),
            ("40-70", "40 to 70 cm"),
            ("70-120", "70 to 120 cm"),
            ("120-200", "120 to 200 cm"),
            ("200-", "Over 200 cm"),
        ],
    },
    {
        "key": "price",
        "label": "Price",
        "kind": "range",
        "options": [
            ("0-100", "Under 100 EUR"),
            ("100-250", "100 to 250 EUR"),
            ("250-500", "250 to 500 EUR"),
            ("500-1000", "500 to 1,000 EUR"),
            ("1000-2500", "1,000 to 2,500 EUR"),
            ("2500-", "Over 2,500 EUR"),
        ],
    },
]
SUBCATEGORIES = {
    "Fountains": ("fountain",),
    "Benches & tables": ("bench", "table"),
    "Planters & urns": ("planter", "urn"),
    "Bird baths": ("bird bath",),
}
OTHER_SUBCATEGORY = "Garden ornaments"
LEAD_SKU = "TBD-52"
SMALL_WORDS = {"a", "an", "and", "in", "of", "on", "the", "with"}


def category_mock(request: HttpRequest) -> HttpResponse:
    """Render the category page design with hand-picked garden products.

    Used while the design is worked out: the filters run in the browser, and
    material, subject, subcategory and the display name are guessed from the
    product name because no attributes exist yet.
    """
    skus = dict(
        ProductVariant.objects.filter(sku__in=GARDEN_SKUS).values_list(
            "product_id", "sku"
        )
    )
    products = (
        Product.objects.filter(pk__in=skus)
        .annotate(min_price=Min("variants__price"))
        .prefetch_related("images")
    )
    details = {
        product_id: (size_mm, available)
        for product_id, size_mm, available in Product.objects.filter(
            pk__in=skus
        ).values_list(
            "pk",
            Greatest(
                Max("variants__height_mm"),
                Max("variants__width_mm"),
                Max("variants__depth_mm"),
            ),
            Sum("variants__supplier_stocks__quantity_available"),
        )
    }
    cards = []
    lead = None
    for product in sorted(
        products, key=lambda product: GARDEN_SKUS.index(skus[product.pk])
    ):
        size_mm, available = details[product.pk]
        material = _label(product.name, MATERIALS)
        card = {
            "product": product,
            "name": _display_name(product.name, material),
            "material": material,
            "subject": _label(product.name, SUBJECTS),
            "subcategory": _label(product.name, SUBCATEGORIES) or OTHER_SUBCATEGORY,
            "size_cm": round(size_mm / 10) if size_mm else None,
            "is_sold_out": not available or available <= 0,
        }
        cards.append(card)
        if skus[product.pk] == LEAD_SKU:
            lead = card
    cards.sort(key=lambda card: card["is_sold_out"])
    counts = Counter(card["subcategory"] for card in cards)
    context = {
        "cards": cards,
        "lead": lead,
        "facets": FACETS,
        "subcategories": [
            {"label": label, "count": counts[label]}
            for label in [*SUBCATEGORIES, OTHER_SUBCATEGORY]
        ],
    }
    return render(request, "shop/pages/category.html", context)


def _display_name(name: str, material: str) -> str:
    """Title-case name without its article, and its material if two words remain."""
    title, _, finish = re.sub(r"^an? ", "", name.lower()).partition(" - ")
    shorter = re.sub(rf"\b{re.escape(material.lower())}\b ?", "", title, count=1)
    if material and len(shorter.split()) >= 2:
        title = shorter
    return ", ".join(_title_case(part) for part in (title, finish) if part)


def _title_case(text: str) -> str:
    """Capitalise each word of text except small words after the first."""
    return " ".join(
        word if index and word in SMALL_WORDS else word.capitalize()
        for index, word in enumerate(text.split())
    )


def _label(name: str, labels: Mapping[str, tuple[str, ...]]) -> str:
    """Return the first label with a keyword in name, or "" when none match."""
    lowered = f"{name.lower()} "
    return next(
        (
            label
            for label, keywords in labels.items()
            if any(keyword in lowered for keyword in keywords)
        ),
        "",
    )
