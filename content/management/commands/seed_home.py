from pathlib import Path
from typing import Any

from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import models, transaction

from catalog.models import Category, Product, ProductVariant
from content.models import Hero, PopularSearch, Room, SelectedPiece, Spotlight

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"

HERO: dict[str, Any] = {
    "sku": "TBB-156",
    "title": "Say *less.*",
    "text": "Bronze sculpture that speaks for the room.",
    "button_label": "Explore the collection",
    "button_url": "/category/",
    "alt": "Bronze sculpture of a fragmented face with a finger raised to its lips",
    "image": "hero-desktop.webp",
    "mobile_image": "hero-mobile.webp",
}
SPOTLIGHT: dict[str, Any] = {
    "sku": "TBB-23",
    "title": "Here the chase is already *over.*",
    "text": (
        "Diana is usually shown mid-stride, bow drawn. Here she stands at ease "
        "beside a tree stump, the unstrung bow resting in one hand and the quiver "
        "still full."
    ),
    "button_label": "Meet Diana",
    "alt": (
        "Bronze statuette of Diana the Huntress on an oak console table in a hallway"
    ),
    "detail_alt": "Detail of the face, hair and quiver of arrows",
    "image": "spotlight.webp",
    "detail_image": "spotlight-detail.webp",
}
SELECTED = [
    ("MG-75", "bull.webp"),
    ("TA-132", "lamp.webp"),
    ("GV-87", "vase.webp"),
    ("HL-228", "bulldog.webp"),
]
ROOMS: list[dict[str, Any]] = [
    {
        "sku": "TBD-52",
        "category": "garden",
        "title": "Garden & Terrace",
        "text": "Fountains, benches, large bronzes",
        "alt": "Bronze heron fountain beside a pond on a stone terrace",
        "pin_left": 60,
        "pin_top": 37,
        "image": "garden.webp",
    },
    {
        "sku": "TBE-52",
        "title": "Living Room",
        "text": "For shelves, mantels and sideboards",
        "alt": "Bronze art deco horse on an oak sideboard",
        "pin_left": 58,
        "pin_top": 38,
        "image": "living-room.webp",
    },
    {
        "sku": "IM-10",
        "title": "Study & Desk",
        "text": "Instruments, bookends, small bronzes",
        "alt": "Brass telescope on a tripod beside a writing desk",
        "pin_left": 64,
        "pin_top": 27,
        "image": "study.webp",
    },
    {
        "sku": "YY-1",
        "title": "Hallway & Entrance",
        "text": "Mirrors, columns, statement pieces",
        "alt": "Bronze stag on a console table under a round mirror",
        "pin_left": 74,
        "pin_top": 30,
        "image": "hallway.webp",
    },
]
IMAGE_FIELDS = ("image", "mobile_image", "detail_image")
POPULAR_SEARCHES = ("Heron", "Art Deco", "Garden fountain", "Diana", "Tiffany")


class Command(BaseCommand):
    help = (
        "Create the home page content: the hero, the piece in focus, the selected "
        "pieces and the rooms, and the search panel's popular searches. Run "
        "seed_catalog first, which publishes the pieces they show. Content that "
        "already exists is left as it is."
    )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        skus = [HERO["sku"], SPOTLIGHT["sku"], *(sku for sku, _ in SELECTED)]
        skus += [room["sku"] for room in ROOMS]
        products = {
            variant.sku: variant.product
            for variant in ProductVariant.objects.filter(sku__in=skus).select_related(
                "product"
            )
        }
        created = []
        missing = []
        if not Hero.objects.exists():
            _create(Hero, HERO, product=products.get(HERO["sku"]))
            created.append("hero")
        if not Spotlight.objects.exists():
            if SPOTLIGHT["sku"] in products:
                _create(Spotlight, SPOTLIGHT, product=products[SPOTLIGHT["sku"]])
                created.append("spotlight")
            else:
                missing.append(SPOTLIGHT["sku"])
        for order, (sku, image) in enumerate(SELECTED):
            if sku not in products:
                missing.append(sku)
            elif not SelectedPiece.objects.filter(product=products[sku]).exists():
                _create(
                    SelectedPiece,
                    {"image": image, "sortable_order": order},
                    product=products[sku],
                )
                created.append(sku)
        for order, room in enumerate(ROOMS):
            if room["sku"] not in products:
                missing.append(room["sku"])
            elif not Room.objects.filter(title=room["title"]).exists():
                category = Category.objects.filter(slug=room.get("category")).first()
                _create(
                    Room,
                    {**room, "category": category, "sortable_order": order},
                    product=products[room["sku"]],
                )
                created.append(room["title"])
        if not PopularSearch.objects.exists():
            PopularSearch.objects.bulk_create(
                PopularSearch(term=term, sortable_order=order)
                for order, term in enumerate(POPULAR_SEARCHES)
            )
            created.append("popular searches")
        self.stdout.write(
            self.style.SUCCESS(f"Created: {', '.join(created) or 'nothing'}.")
        )
        if missing:
            self.stdout.write(
                self.style.WARNING(f"Not in the catalogue: {', '.join(missing)}.")
            )


def _create(
    model: type[models.Model], row: dict[str, Any], *, product: Product | None
) -> None:
    """Save one content row, storing its seed files as its image fields."""
    fields = {
        key: value
        for key, value in row.items()
        if key != "sku" and key not in IMAGE_FIELDS
    }
    instance = model(product=product, **fields)
    for field in IMAGE_FIELDS:
        if field in row:
            with (SEED_DIR / row[field]).open("rb") as source:
                getattr(instance, field).save(row[field], File(source), save=False)
    instance.save()
