from pathlib import Path
from typing import Any

from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify

from catalog.models import (
    Attribute,
    AttributeValue,
    Product,
    ProductImage,
    ProductTypeAttribute,
)
from catalog.services import set_product_attribute_values
from content.models import Craft, CraftStep, Story

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"

SKU = "TBB-23"
DESCRIPTION = "The goddess at rest after the hunt, bow in hand, cast in solid bronze."
GALLERY = [
    (
        "diana-front.webp",
        "Bronze statuette of Diana the Huntress, seen from the front",
    ),
    ("diana-face.webp", "Detail of the face, hair and quiver of arrows"),
    (
        "diana-drapery.webp",
        "Detail of the tunic drapery and the hand holding the bow",
    ),
    (
        "diana-base.webp",
        "Detail of the hand holding a game bird beside the tree stump and base",
    ),
]
FACTS = {
    "Finish": "Brown patina, hand-rubbed highlights",
    "Placement": "Indoors, or a sheltered terrace",
}
STORY = {
    "title": "Here the chase is already *over.*",
    "text": (
        "Diana is usually shown mid-stride, bow drawn. Here she stands at ease "
        "beside a tree stump, a game bird hanging from one hand and the unstrung "
        "bow resting in the other. The quiver is still full. Her eyes are lowered, "
        "more thoughtful than triumphant.\n\n"
        "The short hunting tunic is gathered at the waist and falls in deep folds, "
        "which is where the patina does its best work: dark in the hollows, warm "
        "brown where the bronze has been rubbed back on the shoulders, knees and "
        "brow."
    ),
    "aside_title": "Who is Diana?",
    "aside_lead": (
        "The Roman goddess of the hunt, the moon and wild places. The Greeks "
        "called her Artemis."
    ),
    "aside_text": (
        "The bow and quiver are how you recognise her. The bird is rarer: "
        "sculptors added it to show a hunt that has ended well."
    ),
    "alt": "The statuette on an oak console table in a hallway",
    "size_text": (
        "At 133 cm she stands half as tall again as a dining chair, about chest "
        "height on an adult. She belongs on the floor or on a low plinth, where "
        "her lowered eyes meet yours.\n\n"
        "At 29 kg she takes two people to move. Lift from the base, not the bow."
    ),
}
STORY_IMAGE = "spotlight.webp"
CRAFT = {
    "title": "Cast the old *way.*",
    "text": (
        "Lost-wax casting has barely changed in five thousand years. It is slow, "
        "and it leaves small differences from one cast to the next, which is the "
        "point."
    ),
    "alt": (
        "The folds of the bronze tunic in low light, dark in the hollows and warm "
        "brown on the ridges"
    ),
    "care_text": (
        "Dust with a soft dry cloth. Once or twice a year, a thin coat of clear "
        "wax polish keeps the patina deep.\n\n"
        "No metal polish and no abrasives: they strip the colour. Outdoors the "
        "bronze will slowly turn green, which some people prefer."
    ),
}
CRAFT_MATERIAL = "bronze"
CRAFT_IMAGE = "bronze-patina.webp"
STEPS = [
    (
        "Wax",
        (
            "A wax copy of the figure is coated in a ceramic shell, then fired "
            "until the wax runs out and leaves a hollow mould."
        ),
    ),
    (
        "Bronze",
        (
            "Molten bronze is poured into the shell. Once it cools the shell is "
            "broken away and the seams are chased by hand."
        ),
    ),
    (
        "Patina",
        (
            "The surface is coloured with heat and chemicals, then rubbed back on "
            "the high points and sealed with wax."
        ),
    ),
]


class Command(BaseCommand):
    help = (
        "Create the written parts of the product page: the description, styled "
        "photos, facts and story of Diana the Huntress, and the making and care "
        "of bronze. Run seed_catalog first. Parts that already exist are left as "
        "they are."
    )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        created = []
        product = Product.objects.filter(variants__sku=SKU).first()
        if product is None:
            self.stdout.write(self.style.WARNING(f"Not in the catalogue: {SKU}."))
        else:
            created += self._seed_piece(product=product)
        material = AttributeValue.objects.filter(
            attribute__slug="material", slug=CRAFT_MATERIAL
        ).first()
        if material is None:
            self.stdout.write(
                self.style.WARNING(f"No material value: {CRAFT_MATERIAL}.")
            )
        elif not Craft.objects.filter(material=material).exists():
            craft = Craft(material=material, **CRAFT)
            _attach(craft, CRAFT_IMAGE)
            craft.save()
            CraftStep.objects.bulk_create(
                CraftStep(craft=craft, title=title, text=text, sortable_order=order)
                for order, (title, text) in enumerate(STEPS)
            )
            created.append("craft")
        self.stdout.write(
            self.style.SUCCESS(f"Created: {', '.join(created) or 'nothing'}.")
        )

    def _seed_piece(self, *, product: Product) -> list[str]:
        """Give the piece its missing description, photos, facts and story."""
        created = []
        if not product.description:
            product.description = DESCRIPTION
            product.save(update_fields=["description", "last_updated_at"])
            created.append("description")
        if not ProductImage.objects.filter(product=product, is_styled=True).exists():
            for order, (filename, alt) in enumerate(GALLERY, start=1):
                image = ProductImage(
                    product=product, alt=alt, is_styled=True, sortable_order=order
                )
                _attach(image, filename)
                image.save()
            created.append("photos")
        if self._seed_facts(product=product):
            created.append("facts")
        if not Story.objects.filter(product=product).exists():
            story = Story(product=product, **STORY)
            _attach(story, STORY_IMAGE)
            story.save()
            created.append("story")
        return created

    def _seed_facts(self, *, product: Product) -> bool:
        """Add the values of FACTS the product lacks; tell whether any was added."""
        values = list(product.attribute_values.select_related("attribute"))
        slugs = {value.attribute.slug for value in values}
        added = []
        for order, (name, text) in enumerate(FACTS.items(), start=10):
            if slugify(name) in slugs:
                continue
            attribute, _ = Attribute.objects.get_or_create(
                slug=slugify(name),
                defaults={
                    "name": name,
                    "is_filterable": False,
                    "sortable_order": order,
                },
            )
            ProductTypeAttribute.objects.get_or_create(
                product_type_id=product.product_type_id, attribute=attribute
            )
            value, _ = AttributeValue.objects.get_or_create(
                attribute=attribute, slug=slugify(text), defaults={"name": text}
            )
            added.append(value)
        if added:
            set_product_attribute_values(product=product, values=[*values, *added])
        return bool(added)


def _attach(instance: ProductImage | Story | Craft, filename: str) -> None:
    """Store the seed file as the instance's image without saving the row."""
    with (SEED_DIR / filename).open("rb") as source:
        instance.image.save(filename, File(source), save=False)
