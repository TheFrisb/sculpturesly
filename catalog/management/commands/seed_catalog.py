from collections.abc import Iterator
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import IntegrityError, transaction
from django.utils.text import slugify

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.services import (
    move_category,
    publish_product,
    set_product_attribute_values,
    update_search_vectors_of,
)
from common.commands import attach_file
from common.exceptions import BusinessError

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"

ATTRIBUTES = {
    "Material": [
        "Bronze",
        "Brass",
        "Copper",
        "Cast iron",
        "Iron",
        "Aluminium",
        "Tin",
        "Marble",
        "Cast stone",
        "Resin",
        "Porcelain",
        "Ceramic",
        "Glass",
        "Cameo glass",
        "Stained glass",
        "Wood",
    ],
    "Subject": [
        "Women",
        "Men",
        "Children & cherubs",
        "Nudes",
        "Dancers",
        "Mythology & religion",
        "Fantasy",
        "Horses",
        "Dogs",
        "Cats & big cats",
        "Farm animals",
        "Wild animals",
        "Birds",
        "Sea life",
        "Flowers & insects",
        "Abstract",
    ],
    "Placement": ["Indoors", "Sheltered terrace", "Outdoors all year"],
}
UPDATED_FIELDS = ("name", "description", "noun")

CATEGORIES: list[dict[str, Any]] = [
    {
        "slug": "bronze",
        "name": "Bronze",
        "alt": "Bronze statuette of a huntress with bow and quiver",
        "children": [
            {
                "slug": "bronze-animals",
                "name": "Animals",
                "description": (
                    "Horses, bulls, stags, dogs, big cats and other animals in bronze."
                ),
                "noun": "sculpture",
            },
            {
                "slug": "bronze-birds",
                "name": "Birds",
                "description": (
                    "Eagles, herons, owls, cranes and other birds in bronze."
                ),
                "noun": "sculpture",
            },
            {
                "slug": "bronze-dancers",
                "name": "Dancers",
                "description": (
                    "Ballerinas, Art Deco dancers and acrobats in bronze, many on "
                    "a marble base."
                ),
                "noun": "sculpture",
            },
            {
                "slug": "bronze-mythology",
                "name": "Mythology & religion",
                "description": (
                    "Gods, goddesses and heroes of myth, angels, saints and "
                    "Buddhas in bronze."
                ),
                "noun": "sculpture",
            },
            {
                "slug": "bronze-women",
                "name": "Women & nudes",
                "description": (
                    "Female figures and nudes in bronze, standing, seated and "
                    "reclining."
                ),
                "noun": "sculpture",
            },
            {
                "slug": "bronze-children",
                "name": "Children",
                "description": "Boys, girls, cherubs and putti in bronze.",
                "noun": "sculpture",
            },
            {
                "slug": "bronze-figures",
                "name": "Figures & portraits",
                "description": (
                    "Men, couples, busts, athletes, soldiers and other figures in "
                    "bronze that are neither dancers nor from myth."
                ),
                "noun": "sculpture",
            },
            {
                "slug": "bronze-fantasy",
                "name": "Goblins & fantasy",
                "description": (
                    "Goblins, fairies, dragons, gargoyles and other creatures of "
                    "fantasy in bronze."
                ),
                "noun": "sculpture",
            },
        ],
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
            {"slug": "fountains", "name": "Fountains", "noun": "fountain"},
            {"slug": "benches-tables", "name": "Garden furniture"},
            {"slug": "planters-urns", "name": "Planters & urns"},
            {"slug": "bird-baths", "name": "Bird baths & feeders"},
            {
                "slug": "garden-statues",
                "name": "Garden statues",
                "description": (
                    "Figures and animals in cast iron, cast stone and resin that "
                    "stand in the garden: lions, roosters, frogs, fairies and "
                    "cherubs."
                ),
                "noun": "garden statue",
            },
            {
                "slug": "garden-ornaments",
                "name": "Garden ornaments",
                "description": (
                    "Sundials, weathervanes, garden stakes, arches, hitching "
                    "posts and thermometers: the smaller accents of a garden."
                ),
            },
        ],
    },
    {
        "slug": "glass",
        "name": "Glass",
        "alt": "Colourful art glass owl figurine",
        "children": [
            {
                "slug": "glass-vases",
                "name": "Vases & bowls",
                "description": (
                    "Cameo glass vases with landscapes and flowers, and "
                    "Murano-style vases and bowls."
                ),
            },
            {
                "slug": "glass-sculptures",
                "name": "Glass sculptures",
                "description": (
                    "Murano-style animals, fish, clowns and abstract forms in "
                    "coloured glass."
                ),
                "noun": "sculpture",
            },
        ],
    },
    {
        "slug": "curiosities",
        "name": "Curiosities",
        "alt": "Copper and brass diving helmet",
        "children": [
            {
                "slug": "models-tin-toys",
                "name": "Models & tin toys",
                "description": (
                    "Tin cars, motorcycles, aeroplanes, ships and robots, made to "
                    "be looked at rather than played with."
                ),
                "noun": "model",
            },
            {
                "slug": "money-banks",
                "name": "Money banks",
                "description": (
                    "Mechanical and still money banks in painted cast iron."
                ),
                "noun": "money bank",
            },
            {
                "slug": "instruments-clocks",
                "name": "Instruments, globes & clocks",
                "description": (
                    "Telescopes, compasses, sextants, diving helmets, globes, "
                    "clocks and gramophones."
                ),
            },
            {
                "slug": "skulls-oddities",
                "name": "Skulls & oddities",
                "description": (
                    "Skulls, anatomical models and other strange objects that "
                    "belong in a cabinet of curiosities."
                ),
            },
        ],
    },
    {
        "slug": "figurines",
        "name": "Figurines & statues",
        "description": (
            "Animals, figures, busts and pop art in cast iron, resin and "
            "porcelain, for a shelf, a desk or the floor. Bronze pieces are "
            "under Bronze."
        ),
        "children": [
            {
                "slug": "animal-figurines",
                "name": "Animal figurines",
                "description": (
                    "Dogs, cats, birds, frogs and other animals in cast iron, "
                    "resin and porcelain."
                ),
                "noun": "figurine",
            },
            {
                "slug": "figures-statuettes",
                "name": "Figures & statuettes",
                "description": (
                    "Dancers, children, butlers and other human figures in cast "
                    "iron, resin and porcelain."
                ),
                "noun": "figurine",
            },
            {
                "slug": "busts-heads",
                "name": "Busts & heads",
                "description": (
                    "Busts and heads of thinkers, composers, gods and rulers."
                ),
                "noun": "bust",
            },
            {
                "slug": "pop",
                "name": "Pop art",
                "alt": "Gold bulldog figurine wearing black sunglasses and a tie",
            },
        ],
    },
    {
        "slug": "lighting",
        "name": "Lighting",
        "alt": "Stained glass table lamp with a floral shade",
        "children": [
            {
                "slug": "table-lamps",
                "name": "Table lamps",
                "description": (
                    "Tiffany-style stained glass lamps and figural lamps for a "
                    "table, a desk or a sideboard."
                ),
                "noun": "table lamp",
            },
            {
                "slug": "lanterns",
                "name": "Lanterns",
                "description": (
                    "Tin and iron lanterns for a candle: standing, hanging or on "
                    "a tall stand."
                ),
                "noun": "lantern",
            },
            {
                "slug": "candle-holders",
                "name": "Candle holders & candelabra",
                "description": (
                    "Candlesticks, candle holders and candelabra in bronze, "
                    "brass and cast iron, single and as a pair."
                ),
            },
            {
                "slug": "wall-lights",
                "name": "Wall lights",
                "description": "Wall sconces and appliqués, for candles or wired.",
                "noun": "wall light",
            },
        ],
    },
    {
        "slug": "interiors",
        "name": "Interiors",
        "description": (
            "Mirrors, tableware, bookends, vases, hooks and small furniture: "
            "pieces for the mantelpiece, the table, the wall and the hall."
        ),
        "children": [
            {
                "slug": "mirrors",
                "name": "Mirrors",
                "description": "Wall and overmantle mirrors in ornate frames.",
                "noun": "mirror",
            },
            {
                "slug": "tableware",
                "name": "Tableware",
                "description": (
                    "Bowls, centrepieces, trays, menu stands, bottle holders and "
                    "other pieces for the table and the bar."
                ),
            },
            {
                "slug": "bookends",
                "name": "Bookends",
                "description": "Bookends, sold as a pair.",
            },
            {
                "slug": "vases-urns-boxes",
                "name": "Vases, urns & boxes",
                "description": (
                    "Vases, lidded urns, jewellery boxes and caskets in "
                    "porcelain, bronze, brass and wood. Glass vases are under "
                    "Glass."
                ),
            },
            {
                "slug": "wall-decor",
                "name": "Wall décor",
                "description": (
                    "Plaques, signs, masks, reliefs and wall brackets, for a "
                    "wall indoors or out."
                ),
            },
            {
                "slug": "hooks-door-furniture",
                "name": "Hooks & door furniture",
                "description": (
                    "Coat hooks, key racks, door knockers, door stops, handles "
                    "and bells in cast iron and brass."
                ),
            },
            {
                "slug": "furniture-stands",
                "name": "Furniture & stands",
                "description": (
                    "Side tables, stools, pedestals, plant stands, umbrella "
                    "stands and magazine racks."
                ),
            },
        ],
    },
]
LEAD = ("garden", "TBD-52", "garden-lead.webp")

PRODUCTS = {
    "TBB-89": ("Heron Fountain", "fountains", "Bronze", "Birds"),
    "NH-68": ("Garden Bench", "benches-tables", "Cast iron", ""),
    "TBA-143": ("Fountain with 4 Women", "fountains", "Bronze", "Women"),
    "GD-3": ("Antique Style Garden Urn", "planters-urns", "Cast stone", ""),
    "TBB-148": ("Fountain Frog with Dragonfly", "fountains", "Bronze", "Wild animals"),
    "MB-107": ("Cast Iron Urn", "planters-urns", "Cast iron", ""),
    "TBA-288": ("Two Tier Fountain", "fountains", "Bronze", ""),
    "RW-14": ("White Garden Bench", "benches-tables", "Iron", ""),
    "TBF-38": ("Boy with Fish Fountain", "fountains", "Bronze", "Children & cherubs"),
    "XX-74": ("Oriental Style Figural Planter", "planters-urns", "Bronze", ""),
    "NH-40": ("Bird Bath", "bird-baths", "Cast iron", ""),
    "TBB-139": ("Pair of Pelicans on a Log Fountains", "fountains", "Bronze", "Birds"),
    "TZ-38": ("Demi Round Tree Bench, Brown", "benches-tables", "Iron", ""),
    "UP-69": ("Urn on Stand", "planters-urns", "Bronze", ""),
    "TBD-52": ("Heron Fountain", "fountains", "Bronze", "Birds"),
    "MB-133": (
        "Griffin Mounted Planter on Stand",
        "planters-urns",
        "Cast iron",
        "Fantasy",
    ),
    "TBF-36": ("Figural Art Deco Fountain", "fountains", "Bronze", ""),
    "XZ-54": ("Bird Bath, Antique Blue", "bird-baths", "Iron", ""),
    "MB-116": ("Cast Iron Fountain", "fountains", "Cast iron", ""),
    "DZ-207": ("Garden Bench, Old Grey", "benches-tables", "Iron", ""),
    "NH-71": ("Monkey Planter", "planters-urns", "Cast iron", "Wild animals"),
    "TBA-43": ("Jumping Frog Fountain", "fountains", "Bronze", "Wild animals"),
    "MB-139": ("Sundial on Stand", "garden-ornaments", "Cast iron", ""),
    "RC-6": ("Rusty Putto Bird Bath", "bird-baths", "Cast iron", "Children & cherubs"),
    "TBB-187": (
        "3 Fishing Children Fountain",
        "fountains",
        "Bronze",
        "Children & cherubs",
    ),
    "RW-54": ("Pair of Planters on Stand, White", "planters-urns", "Iron", ""),
    "TE-526": ("Marble Fountain", "fountains", "Marble", ""),
    "XW-51": ("Garden Arch", "garden-ornaments", "Iron", ""),
    "MB-5": ("Garden Bench", "benches-tables", "Cast iron", ""),
    "GD-5": ("Antique Style Winged Face Planter", "planters-urns", "Cast stone", ""),
    "DSTZ-41": ("Rooster Weathervane", "garden-ornaments", "Iron", "Birds"),
    "XZ-41": ("Round Garden Table", "benches-tables", "Iron", ""),
    "CW-111": (
        "Sculpture of a Woman Holding Flowers",
        "garden-statues",
        "Resin",
        "Women",
    ),
    "XL-103": ("Wall Fountain", "fountains", "Cast iron", ""),
    "NH-67": ("Hen Silhouette Garden Stake", "garden-ornaments", "Cast iron", "Birds"),
    "TZ-61": ("Leaf Shaped Bird Bath", "bird-baths", "Iron", ""),
    "TBD-28": ("Neptune Fountain", "fountains", "Bronze", "Mythology & religion"),
    "TBA-220": ("Large Peacock Urn", "planters-urns", "Bronze", "Birds"),
    "TBA-85": ("Marlin Fountain", "fountains", "Bronze", "Sea life"),
    "TBA-141": ("Fountain with 3 Horses", "fountains", "Bronze", "Horses"),
    "TBB-156": ("Hush", "bronze-figures", "Bronze", ""),
    "TBB-23": (
        "Diana the Huntress",
        "bronze-mythology",
        "Bronze",
        "Mythology & religion",
    ),
    "TBE-52": ("Art Deco Horse", "bronze-animals", "Bronze", "Horses"),
    "YY-1": ("Stag on a Rock", "bronze-animals", "Bronze", "Wild animals"),
    "MG-75": ("Murano Bull", "glass-sculptures", "Glass", "Farm animals"),
    "GV-87": ("Peony Cameo Vase", "glass-vases", "Cameo glass", ""),
    "TA-132": ("Tiffany Table Lamp", "table-lamps", "Stained glass", ""),
    "HL-228": ("Bulldog in Sunglasses", "pop", "Resin", "Dogs"),
    "IM-10": ("Brass Telescope on Stand", "instruments-clocks", "Brass", ""),
}


class Command(BaseCommand):
    help = (
        "Create the storefront's categories and filter attributes, and name, "
        "categorise and publish the pieces its pages show. Rows that already "
        "exist and products that are already published are left as they are, "
        "unless --update is given."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--update",
            action="store_true",
            help="Also bring the categories and lists that exist to what is "
            "written here: a category's name, parent, description, noun and "
            "place among its siblings, a list's input type and the order of "
            "its values. Slugs, photos, headlines and notes stay, and nothing "
            "is deleted.",
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        values = self._seed_attributes(update=options["update"])
        categories, created, updated = self._seed_categories(update=options["update"])
        published, missing, held = self._seed_products(
            categories=categories, values=values
        )
        self._seed_lead(categories=categories)
        self.stdout.write(
            self.style.SUCCESS(
                f"Categories created: {created}, updated: {updated}. "
                f"Products published: {published}."
            )
        )
        if missing:
            self.stdout.write(
                self.style.WARNING(f"Not in the catalogue: {', '.join(missing)}.")
            )
        for sku, reason in held:
            self.stdout.write(self.style.WARNING(f"Not published, {sku}: {reason}"))

    def _seed_attributes(self, *, update: bool) -> dict[str, AttributeValue]:
        """Create the missing attributes and values; return the values by name.

        With update, an attribute that exists becomes a multiselect and its values
        take the order they have in ATTRIBUTES.
        """
        values = {}
        many = Attribute.InputType.MULTISELECT
        for order, (name, names) in enumerate(ATTRIBUTES.items()):
            attribute, created = Attribute.objects.get_or_create(
                slug=slugify(name),
                defaults={"name": name, "input_type": many, "sortable_order": order},
            )
            if update and not created and attribute.input_type != many:
                attribute.input_type = many
                attribute.save(update_fields=["input_type", "last_updated_at"])
            for position, value_name in enumerate(names):
                value, created = AttributeValue.objects.get_or_create(
                    attribute=attribute,
                    slug=slugify(value_name),
                    defaults={"name": value_name, "sortable_order": position},
                )
                if update and not created and value.sortable_order != position:
                    value.sortable_order = position
                    value.save(update_fields=["sortable_order", "last_updated_at"])
                values[value_name] = value
        return values

    def _seed_categories(self, *, update: bool) -> tuple[dict[str, Category], int, int]:
        """Create the missing categories, and with update reshape those that exist.

        Returns:
            Every category of CATEGORIES by slug, the number created and the number
            updated.
        """
        categories = {}
        created_count = updated_count = 0
        for row, parent_slug, order in _category_rows():
            fields = {
                key: value
                for key, value in row.items()
                if key not in ("slug", "children")
            }
            parent = categories.get(parent_slug)
            try:
                category, created = Category.objects.get_or_create(
                    slug=row["slug"],
                    defaults={**fields, "parent": parent, "sortable_order": order},
                )
            except IntegrityError as exc:
                raise CommandError(
                    f"The category {row['name']} exists under another slug than "
                    f"{row['slug']}; nothing was saved."
                ) from exc
            if created and (SEED_DIR / f"{row['slug']}.webp").exists():
                attach_file(instance=category, path=SEED_DIR / f"{row['slug']}.webp")
                category.save()
            created_count += created
            if update and not created:
                updated_count += _reshape(
                    category=category, parent=parent, order=order, fields=fields
                )
            categories[category.slug] = category
        return categories, created_count, updated_count

    def _seed_products(
        self, *, categories: dict[str, Category], values: dict[str, AttributeValue]
    ) -> tuple[int, list[str], list[tuple[str, str]]]:
        """Name, file and publish the unpublished products of PRODUCTS.

        Filing sets the category and replaces the attribute values.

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
            try:
                set_product_attribute_values(
                    product=product,
                    values=[values[label] for label in (material, subject) if label],
                )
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
            attach_file(instance=category, path=SEED_DIR / filename, field="lead_image")
        category.save()


def _category_rows() -> Iterator[tuple[dict[str, Any], str | None, int]]:
    """Yield each row of CATEGORIES after its parent: row, parent slug, place."""
    for order, row in enumerate(CATEGORIES):
        yield row, None, order
        for position, child in enumerate(row.get("children", ())):
            yield child, row["slug"], position


def _reshape(
    *, category: Category, parent: Category | None, order: int, fields: dict[str, Any]
) -> bool:
    """Bring an existing category to its row of CATEGORIES; return whether it changed.

    Covers its parent, its place among its siblings and UPDATED_FIELDS, through the
    catalog services that keep the search index right.
    """
    wanted = {
        "sortable_order": order,
        **{name: fields[name] for name in UPDATED_FIELDS if name in fields},
    }
    changed = [
        name for name, value in wanted.items() if getattr(category, name) != value
    ]
    for name in changed:
        setattr(category, name, wanted[name])
    if changed:
        category.save(update_fields=[*changed, "last_updated_at"])
    is_moved = category.parent_id != (parent.pk if parent else None)
    if is_moved:
        move_category(category=category, parent=parent)
    elif "name" in changed:
        update_search_vectors_of(category=category)
    return bool(changed) or is_moved
