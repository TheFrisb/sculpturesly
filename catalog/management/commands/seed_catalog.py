from pathlib import Path
from typing import Any

from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils.text import slugify

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.services import publish_product, set_product_attribute_values
from common.exceptions import BusinessError

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"

ATTRIBUTES = {
    "Material": [
        "Bronze",
        "Cast iron",
        "Iron",
        "Marble",
        "MGO",
        "Resin",
        "Glass",
        "Stained glass",
        "Cameo glass",
        "Brass and wood",
        "Tin",
        "Porcelain",
        "Wood",
        "Aluminium",
        "Brass",
    ],
    "Subject": ["Figures", "Birds", "Animals"],
}

CATEGORIES = [
    {
        "slug": "bronze",
        "name": "Bronze",
        "alt": "Bronze statuette of a huntress with bow and quiver",
    },
    {
        "slug": "garden",
        "name": "Garden",
        "alt": "Bronze garden fountain with three standing figures",
        "heading": "Garden & *Fountains.*",
        "description": (
            "Fountains, benches, urns and planters in bronze, cast iron and "
            "marble, made to live outdoors."
        ),
        "note_title": (
            "Bronze turns green in the rain, cast iron goes rust-brown. "
            "*Both are part of the charm.*"
        ),
        "note_text": (
            "Bronze and cast iron stay outside all year. Every piece shows its "
            "largest dimension, so you can tell a table-top bird bath from a "
            "two-metre fountain at a glance. The largest pieces travel by "
            "freight carrier."
        ),
        "lead_alt": "Bronze heron fountain beside a pond on a stone terrace",
        "children": [
            ("fountains", "Fountains"),
            ("benches-tables", "Benches & tables"),
            ("planters-urns", "Planters & urns"),
            ("bird-baths", "Bird baths"),
            ("garden-ornaments", "Garden ornaments"),
        ],
    },
    {
        "slug": "glass",
        "name": "Glass",
        "alt": "Colourful art glass owl figurine",
    },
    {
        "slug": "curiosities",
        "name": "Curiosities",
        "alt": "Copper and brass diving helmet",
    },
    {
        "slug": "pop",
        "name": "Pop & Colour",
        "alt": "Gold bulldog figurine wearing black sunglasses and a tie",
    },
    {
        "slug": "lighting",
        "name": "Lighting",
        "alt": "Stained glass table lamp with a floral shade",
    },
    {
        "slug": "interiors",
        "name": "Interiors",
        "description": (
            "Mirrors, tableware, bookends and figurines: smaller pieces for "
            "the mantelpiece, the table and the shelf."
        ),
        "children": [
            ("mirrors", "Mirrors", "Wall and overmantle mirrors in ornate frames."),
            (
                "tableware",
                "Tableware",
                "Bowls, centrepieces, menu stands and other pieces for the table.",
            ),
            ("bookends", "Bookends", "Bookends, sold as a pair."),
            (
                "figurines",
                "Figurines",
                (
                    "Small figures and animals in cast iron, resin and porcelain. "
                    "Bronze pieces are under Bronze."
                ),
            ),
        ],
    },
]
LEAD = ("garden", "TBD-52", "garden-lead.webp")

PRODUCTS = {
    "TBB-89": ("Heron Fountain", "fountains", "Bronze", "Birds"),
    "NH-68": ("Garden Bench", "benches-tables", "Cast iron", ""),
    "TBA-143": ("Fountain with 4 Women", "fountains", "Bronze", "Figures"),
    "GD-3": ("Antique Style Garden Urn", "planters-urns", "MGO", ""),
    "TBB-148": ("Fountain Frog with Dragonfly", "fountains", "Bronze", "Animals"),
    "MB-107": ("Cast Iron Urn", "planters-urns", "Cast iron", ""),
    "TBA-288": ("Two Tier Fountain", "fountains", "Bronze", ""),
    "RW-14": ("White Garden Bench", "benches-tables", "Iron", ""),
    "TBF-38": ("Boy with Fish Fountain", "fountains", "Bronze", "Figures"),
    "XX-74": ("Oriental Style Figural Planter", "planters-urns", "Bronze", "Figures"),
    "NH-40": ("Bird Bath", "bird-baths", "Cast iron", ""),
    "TBB-139": ("Pair of Pelicans on a Log Fountains", "fountains", "Bronze", "Birds"),
    "TZ-38": ("Demi Round Tree Bench, Brown", "benches-tables", "Iron", ""),
    "UP-69": ("Urn on Stand", "planters-urns", "Bronze", ""),
    "TBD-52": ("Heron Fountain", "fountains", "Bronze", "Birds"),
    "MB-133": (
        "Griffin Mounted Planter on Stand",
        "planters-urns",
        "Cast iron",
        "Animals",
    ),
    "TBF-36": ("Figural Art Deco Fountain", "fountains", "Bronze", "Figures"),
    "XZ-54": ("Bird Bath, Antique Blue", "bird-baths", "Iron", ""),
    "MB-116": ("Cast Iron Fountain", "fountains", "Cast iron", ""),
    "DZ-207": ("Garden Bench, Old Grey", "benches-tables", "Iron", ""),
    "NH-71": ("Monkey Planter", "planters-urns", "Cast iron", "Animals"),
    "TBA-43": ("Jumping Frog Fountain", "fountains", "Bronze", "Animals"),
    "MB-139": ("Sundial on Stand", "garden-ornaments", "Cast iron", ""),
    "RC-6": ("Rusty Putto Bird Bath", "bird-baths", "Cast iron", "Figures"),
    "TBB-187": ("3 Fishing Children Fountain", "fountains", "Bronze", "Figures"),
    "RW-54": ("Pair of Planters on Stand, White", "planters-urns", "Iron", ""),
    "TE-526": ("Marble Fountain", "fountains", "Marble", ""),
    "XW-51": ("Garden Arch", "garden-ornaments", "Iron", ""),
    "MB-5": ("Garden Bench", "benches-tables", "Cast iron", ""),
    "GD-5": ("Antique Style Winged Face Planter", "planters-urns", "MGO", ""),
    "DSTZ-41": ("Rooster Weathervane", "garden-ornaments", "Iron", "Birds"),
    "XZ-41": ("Round Garden Table", "benches-tables", "Iron", ""),
    "CW-111": (
        "Sculpture of a Woman Holding Flowers",
        "garden-ornaments",
        "Resin",
        "Figures",
    ),
    "XL-103": ("Wall Fountain", "fountains", "Cast iron", ""),
    "NH-67": ("Hen Silhouette Garden Stake", "garden-ornaments", "Cast iron", "Birds"),
    "TZ-61": ("Leaf Shaped Bird Bath", "bird-baths", "Iron", ""),
    "TBD-28": ("Neptune Fountain", "fountains", "Bronze", "Figures"),
    "TBA-220": ("Large Peacock Urn", "planters-urns", "Bronze", "Birds"),
    "TBA-85": ("Marlin Fountain", "fountains", "Bronze", "Animals"),
    "TBA-141": ("Fountain with 3 Horses", "fountains", "Bronze", "Animals"),
    "TBB-156": ("Hush", "bronze", "Bronze", "Figures"),
    "TBB-23": ("Diana the Huntress", "bronze", "Bronze", "Figures"),
    "TBE-52": ("Art Deco Horse", "bronze", "Bronze", "Animals"),
    "YY-1": ("Stag on a Rock", "bronze", "Bronze", "Animals"),
    "MG-75": ("Murano Bull", "glass", "Glass", "Animals"),
    "GV-87": ("Peony Cameo Vase", "glass", "Cameo glass", ""),
    "TA-132": ("Tiffany Table Lamp", "lighting", "Stained glass", ""),
    "HL-228": ("Bulldog in Sunglasses", "pop", "Resin", "Animals"),
    "IM-10": ("Brass Telescope on Stand", "curiosities", "Brass and wood", ""),
}


class Command(BaseCommand):
    help = (
        "Create the storefront's categories and filter attributes, and name, "
        "categorise and publish the pieces its pages show. Rows that already "
        "exist and products that are already published are left as they are."
    )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        values = self._seed_attributes()
        categories, created = self._seed_categories()
        published, missing, held = self._seed_products(
            categories=categories, values=values
        )
        self._seed_lead(categories=categories)
        self.stdout.write(
            self.style.SUCCESS(
                f"Categories created: {created}. Products published: {published}."
            )
        )
        if missing:
            self.stdout.write(
                self.style.WARNING(f"Not in the catalogue: {', '.join(missing)}.")
            )
        for sku, reason in held:
            self.stdout.write(self.style.WARNING(f"Not published, {sku}: {reason}"))

    def _seed_attributes(self) -> dict[str, AttributeValue]:
        """Create the missing attributes and values; return the values by name."""
        values = {}
        for order, (name, names) in enumerate(ATTRIBUTES.items()):
            attribute, _ = Attribute.objects.get_or_create(
                slug=slugify(name),
                defaults={
                    "name": name,
                    "input_type": Attribute.InputType.MULTISELECT,
                    "sortable_order": order,
                },
            )
            for position, value_name in enumerate(names):
                values[value_name], _ = AttributeValue.objects.get_or_create(
                    attribute=attribute,
                    slug=slugify(value_name),
                    defaults={"name": value_name, "sortable_order": position},
                )
        return values

    def _seed_categories(self) -> tuple[dict[str, Category], int]:
        """Create the missing categories; return all by slug and the number created."""
        categories = {}
        created_count = 0
        for order, row in enumerate(CATEGORIES):
            fields = {
                key: value
                for key, value in row.items()
                if key not in ("slug", "children")
            }
            parent, created = Category.objects.get_or_create(
                slug=row["slug"], defaults={**fields, "sortable_order": order}
            )
            if created and (SEED_DIR / f"{row['slug']}.webp").exists():
                _attach(parent, "image", f"{row['slug']}.webp")
                parent.save()
            created_count += created
            categories[parent.slug] = parent
            children = enumerate(row.get("children", ()))
            for position, (slug, name, *description) in children:
                categories[slug], created = Category.objects.get_or_create(
                    slug=slug,
                    defaults={
                        "name": name,
                        "parent": parent,
                        "description": "".join(description),
                        "sortable_order": position,
                    },
                )
                created_count += created
        return categories, created_count

    def _seed_products(
        self, *, categories: dict[str, Category], values: dict[str, AttributeValue]
    ) -> tuple[int, list[str], list[tuple[str, str]]]:
        """Name, categorise, tag and publish the unpublished products of PRODUCTS.

        Returns:
            The number published, the SKUs not in the catalogue, and the SKU and reason
            of each product that could not be published.
        """
        variants = {
            variant.sku: variant
            for variant in ProductVariant.objects.filter(
                sku__in=PRODUCTS
            ).select_related("product")
        }
        attributes = {value.attribute for value in values.values()}
        for product_type_id in {
            variant.product.product_type_id for variant in variants.values()
        }:
            for attribute in attributes:
                ProductTypeAttribute.objects.get_or_create(
                    product_type_id=product_type_id, attribute=attribute
                )
        published = 0
        held = []
        for sku, (name, category, material, subject) in PRODUCTS.items():
            if sku not in variants or variants[sku].product.is_published:
                continue
            product = variants[sku].product
            product.name = name
            product.category = categories[category]
            product.save(update_fields=["name", "category", "last_updated_at"])
            set_product_attribute_values(
                product=product,
                values=[values[label] for label in (material, subject) if label],
            )
            try:
                publish_product(product=product)
            except BusinessError as exc:
                held.append((sku, " ".join(exc.messages)))
                continue
            published += 1
        return published, [sku for sku in PRODUCTS if sku not in variants], held

    def _seed_lead(self, *, categories: dict[str, Category]) -> None:
        """Set the lead category's product and photo unless it has a lead product."""
        slug, sku, filename = LEAD
        category = categories[slug]
        product = Product.objects.filter(variants__sku=sku).first()
        if category.lead_product_id or product is None:
            return
        category.lead_product = product
        if not category.lead_image:
            _attach(category, "lead_image", filename)
        category.save()


def _attach(instance: Category, field: str, filename: str) -> None:
    """Store the seed file in the instance's image field without saving the row."""
    with (SEED_DIR / filename).open("rb") as source:
        getattr(instance, field).save(filename, File(source), save=False)
