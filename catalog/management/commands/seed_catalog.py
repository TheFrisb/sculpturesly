import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.services import (
    delete_attribute_values,
    move_category,
    publish_product,
    set_product_attribute_values,
    update_search_vectors_of,
)
from common.commands import attach_file, find_seeded_page, rename_seeded_page
from common.exceptions import BusinessError
from content.models import Hero

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"
STRUCTURE = SEED_DIR / "structure.json"
PIECES = SEED_DIR / "pieces.json"
UPDATED_FIELDS = (
    "name",
    "heading",
    "seo_title",
    "noun",
    "description",
    "long_text",
    "rule",
    "short_line",
    "menu_line",
    "all_label",
    "link_attribute",
)
OTHER_KEYS = ("slug", "former_slugs", "subcategories", "links")

type Values = dict[tuple[str, str], AttributeValue]


class Command(BaseCommand):
    help = (
        "Create the storefront's categories and filters as catalog/seed/"
        "structure.json lists them, and name, file and publish the pieces of "
        "catalog/seed/pieces.json, which its pages show. Rows that already exist "
        "and products that are already published are left as they are, unless an "
        "option says otherwise."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--update",
            action="store_true",
            help="Also bring the categories and filters that exist to what the file "
            "says: a category's name, heading, title for search engines, noun, "
            "description, text under the pieces, filing rule, menu texts, parent and "
            "place among its siblings, the filter that its picture links set, a "
            "filter's name, type, filing rule and place, and the name, group, filing "
            "rule and place of its values. A category whose slug the file lists among "
            "its former_slugs gets the new one, and the old address redirects. A text "
            "the file leaves out stays, as do other slugs, photos and notes, and "
            "nothing is deleted.",
        )
        parser.add_argument(
            "--retire-categories",
            action="store_true",
            help="Also switch off the old categories the file lists as retired. Their "
            "pieces stay filed there until they are filed again.",
        )
        parser.add_argument(
            "--retire-values",
            action="store_true",
            help="Also delete the old filter values and filters the file lists as "
            "retired, after taking the values off the products that have them.",
        )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        structure = json.loads(STRUCTURE.read_text(encoding="utf-8"))
        pieces = json.loads(PIECES.read_text(encoding="utf-8"))
        update = options["update"]
        attributes, values = self._seed_attributes(
            rows=structure["attributes"], update=update
        )
        categories, created = self._seed_categories(
            rows=structure["categories"], update=update
        )
        self._seed_products(
            rows=pieces["pieces"],
            categories=categories,
            attributes=attributes,
            values=values,
        )
        retired = structure["retired"]
        if options["retire_categories"]:
            self._retire_categories(slugs=retired["categories"])
        if options["retire_values"]:
            self._retire_values(
                values=retired["values"], attributes=retired["attributes"]
            )
        self._attach_photos(categories=created)
        for row in pieces["leads"]:
            self._seed_lead(row=row, categories=categories)

    def _seed_attributes(
        self, *, rows: list[dict[str, Any]], update: bool
    ) -> tuple[list[Attribute], Values]:
        """Create the missing filters and values, and with update settle the others.

        Returns:
            The filters in the order of the file, and their values by the slugs of
            the filter and the value.
        """
        attributes = []
        values: Values = {}
        created_count = updated_count = 0
        for order, row in enumerate(rows):
            fields = {
                "name": row["name"],
                "input_type": row["input_type"],
                "rule": row["rule"],
                "sortable_order": order,
            }
            attribute, created = Attribute.objects.get_or_create(
                slug=row["slug"], defaults=fields
            )
            if update and not created:
                _settle(row=attribute, fields=fields)
            attributes.append(attribute)
            for place, entry in enumerate(row["values"]):
                fields = {
                    "name": entry["name"],
                    "sortable_order": place,
                    **{key: entry[key] for key in ("group", "rule") if key in entry},
                }
                value, created = AttributeValue.objects.get_or_create(
                    attribute=attribute, slug=entry["slug"], defaults=fields
                )
                created_count += created
                if update and not created:
                    changed = _settle(row=value, fields=fields)
                    updated_count += bool(changed)
                    if "name" in changed:
                        update_search_vectors_of(value=value)
                values[attribute.slug, value.slug] = value
        self._say(f"Filter values created: {created_count}, updated: {updated_count}.")
        return attributes, values

    def _seed_categories(
        self, *, rows: list[dict[str, Any]], update: bool
    ) -> tuple[dict[str, Category], list[Category]]:
        """Create the missing categories, and with update reshape those that exist.

        One that has a former slug of its row is the same category, and takes the new
        slug with update. One that got another slug in the admin keeps it.

        Returns:
            Every category of the file by slug, and the ones that are new.
        """
        categories: dict[str, Category] = {}
        new = []
        updated_count = 0
        for row, parent_slug, order in _category_rows(rows):
            fields = {key: value for key, value in row.items() if key not in OTHER_KEYS}
            if "links" in row:
                fields["link_attribute"] = Attribute.objects.get(slug=row["links"])
            parent = categories.get(parent_slug) if parent_slug else None
            former = row.get("former_slugs", [])
            category = find_seeded_page(
                model=Category, slug=row["slug"], former_slugs=former
            )
            if category is None:
                try:
                    category = Category.objects.create(
                        slug=row["slug"],
                        parent=parent,
                        sortable_order=order,
                        **fields,
                    )
                except IntegrityError as exc:
                    raise CommandError(
                        f"The category {row['name']} exists under another slug than "
                        f"{row['slug']}; nothing was saved."
                    ) from exc
                new.append(category)
            elif update:
                is_renamed = rename_seeded_page(
                    page=category, slug=row["slug"], former_slugs=former
                )
                is_reshaped = _reshape(
                    category=category, parent=parent, order=order, fields=fields
                )
                updated_count += is_renamed or is_reshaped
            categories[row["slug"]] = category
        self._say(f"Categories created: {len(new)}, updated: {updated_count}.")
        return categories, new

    def _seed_products(
        self,
        *,
        rows: list[dict[str, Any]],
        categories: dict[str, Category],
        attributes: list[Attribute],
        values: Values,
    ) -> None:
        """Name, file and publish the unpublished products that rows list.

        Filing sets the category and replaces the attribute values. Every filter is
        given to the product types of the products found.
        """
        variants = {
            variant.sku: variant
            for variant in ProductVariant.objects.filter(
                sku__in=[row["sku"] for row in rows]
            ).select_related("product")
        }
        for product_type_id in {
            variant.product.product_type_id for variant in variants.values()
        }:
            for attribute in attributes:
                ProductTypeAttribute.objects.get_or_create(
                    product_type_id=product_type_id, attribute=attribute
                )
        published = 0
        held = []
        for row in rows:
            variant = variants.get(row["sku"])
            if variant is None or variant.product.is_published:
                continue
            product = variant.product
            product.name = row["name"]
            product.category = categories[row["category"]]
            product.save(update_fields=["name", "category", "last_updated_at"])
            try:
                set_product_attribute_values(
                    product=product,
                    values=[
                        values[attribute, slug]
                        for attribute, slugs in row["values"].items()
                        for slug in slugs
                    ],
                )
                publish_product(product=product)
            except BusinessError as exc:
                held.append((row["sku"], " ".join(exc.messages)))
                continue
            published += 1
        self._say(f"Products published: {published}.")
        missing = [row["sku"] for row in rows if row["sku"] not in variants]
        if missing:
            self._warn(f"Not in the catalogue: {', '.join(missing)}.")
        for sku, reason in held:
            self._warn(f"Not published, {sku}: {reason}")

    def _attach_photos(self, *, categories: list[Category]) -> None:
        """Give each category its photo of the seed folder, if there is one.

        Runs once nothing can refuse any more, as a file is not taken back with the
        transaction.
        """
        for category in categories:
            photo = SEED_DIR / f"{category.slug}.webp"
            if photo.exists():
                attach_file(instance=category, path=photo)
                category.save()

    def _seed_lead(
        self, *, row: dict[str, str], categories: dict[str, Category]
    ) -> None:
        """Give a category its lead piece, and the photo of it that row may name.

        One that has a lead piece keeps it.
        """
        category = categories[row["category"]]
        product = Product.objects.filter(variants__sku=row["sku"]).first()
        if category.lead_product_id or product is None:
            return
        category.lead_product = product
        if "photo" in row and not category.lead_image:
            attach_file(
                instance=category, path=SEED_DIR / row["photo"], field="lead_image"
            )
        category.save()

    def _retire_categories(self, *, slugs: list[str]) -> None:
        """Switch off the categories, and tell what still depends on them.

        Counts the products still filed there and names the slides and rooms of the
        home page that lead to one of them.

        Raises:
            CommandError: when a category that stays is still under one of them, and
                would leave the shop with it.
        """
        stranded = Category.objects.filter(
            parent__slug__in=slugs, is_active=True
        ).exclude(slug__in=slugs)
        if stranded:
            names = ", ".join(str(category) for category in stranded)
            raise CommandError(
                f"Still under a category that goes: {names}. Move them, or add "
                "--update; nothing was saved."
            )
        count = Category.objects.filter(slug__in=slugs, is_active=True).update(
            is_active=False, last_updated_at=timezone.now()
        )
        self._say(f"Categories switched off: {count}.")
        waiting = Product.objects.filter(category__slug__in=slugs).count()
        if waiting:
            self._warn(f"Products to file again, in a category that is off: {waiting}.")
        pages = [reverse("shop:category", args=[slug]) for slug in slugs]
        slides = [
            hero
            for hero in Hero.objects.filter(is_active=True)
            if any(page in hero.button_url for page in pages)
        ]
        for hero in slides:
            self._warn(
                f"On the home page, the hero {hero} leads to a category that is off."
            )

    def _retire_values(
        self, *, values: dict[str, list[str]], attributes: list[str]
    ) -> None:
        """Delete the values, by filter slug, and the filters left without a value."""
        wanted = Q(pk__in=[])
        for attribute, slugs in values.items():
            wanted |= Q(attribute__slug=attribute, slug__in=slugs)
        try:
            count = delete_attribute_values(
                values=AttributeValue.objects.filter(wanted)
            )
        except BusinessError as exc:
            raise CommandError(f"{' '.join(exc.messages)} Nothing was saved.") from exc
        empty = Attribute.objects.filter(slug__in=attributes, values=None)
        names = list(empty.values_list("name", flat=True))
        empty.delete()
        self._say(
            f"Filter values deleted: {count}. Filters deleted: "
            f"{', '.join(names) or 'none'}."
        )

    def _say(self, text: str) -> None:
        self.stdout.write(self.style.SUCCESS(text))

    def _warn(self, text: str) -> None:
        self.stdout.write(self.style.WARNING(text))


def _category_rows(
    rows: list[dict[str, Any]],
) -> Iterator[tuple[dict[str, Any], str | None, int]]:
    """Yield each category row after its parent: row, parent slug, place."""
    for order, row in enumerate(rows):
        yield row, None, order
        for place, child in enumerate(row["subcategories"]):
            yield child, row["slug"], place


def _settle(
    *, row: Attribute | AttributeValue | Category, fields: dict[str, Any]
) -> list[str]:
    """Bring a row that exists to fields; return the names of those that changed."""
    changed = [name for name, value in fields.items() if getattr(row, name) != value]
    for name in changed:
        setattr(row, name, fields[name])
    if changed:
        row.save(update_fields=[*changed, "last_updated_at"])
    return changed


def _reshape(
    *, category: Category, parent: Category | None, order: int, fields: dict[str, Any]
) -> bool:
    """Bring an existing category to its row of the file; return whether it changed.

    Covers its parent, its place among its siblings and UPDATED_FIELDS.
    """
    changed = _settle(
        row=category,
        fields={
            "sortable_order": order,
            **{name: fields[name] for name in UPDATED_FIELDS if name in fields},
        },
    )
    is_moved = category.parent_id != (parent.pk if parent else None)
    if is_moved:
        move_category(category=category, parent=parent)
    return bool(changed) or is_moved
