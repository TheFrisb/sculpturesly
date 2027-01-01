import json
from collections import Counter, defaultdict
from functools import cached_property
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.db.models import Model, QuerySet
from django.utils import timezone

from catalog.models import (
    AttributeValue,
    Collection,
    Product,
    ProductImage,
    ProductVariant,
    SearchEntry,
)
from catalog.services import (
    set_product_attribute_values,
    unpublish_product,
    update_search_vectors,
    update_search_vectors_of,
)
from common.exceptions import BusinessError
from common.images import generate_renditions
from common.slugs import find_by_slug, remember_slug
from discovery.services import count_pages
from suppliers.services import set_variant_weight
from tagging.models import Tag
from tagging.services import merge_tags
from transfer.services import store_photo

SEED_DIR = Path(__file__).resolve().parents[2] / "seed"
CORRECTIONS = SEED_DIR / "corrections.json"
NAMES = SEED_DIR / "names.json"
PHOTOS = SEED_DIR / "photos"
TEXT_FIELDS = ("name", "family", "slug", "description")
PIECE_SECTIONS = ("pieces", "weights", "sizes", "filing", "unpublish", "photos")
SIZE_FIELDS = ("height_mm", "width_mm", "depth_mm")
CHANGED = "changed"
RIGHT = "already right"
KEPT = "kept, edited since"
MISSING = "not found"
OUTCOMES = (CHANGED, RIGHT, KEPT, MISSING)

type Row = dict[str, Any]


class Command(BaseCommand):
    help = (
        "Correct the names, texts, weights, filing, photos and publish states that "
        "catalog/seed/corrections.json lists, on this machine or on the server. A "
        "value changes only while it is still the old one the file names; anything "
        "else is listed as kept, so the command can run again. Run --rename, then "
        "the seed commands with --update, then --pieces, and --names after it for the "
        "names, families and addresses of catalog/seed/names.json."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        step = parser.add_mutually_exclusive_group(required=True)
        step.add_argument(
            "--rename",
            action="store_true",
            help="Rename the filter value, collection, tag and search entry. Run it "
            "before the seed commands, which would make new ones beside them.",
        )
        step.add_argument(
            "--pieces",
            action="store_true",
            help="Correct the pieces. Run it after the seed commands, which make the "
            "filter values it gives.",
        )
        step.add_argument(
            "--names",
            action="store_true",
            help="Give the pieces the names that catalog/seed/names.json lists, with "
            "their family and address. Run it after --pieces, whose names it starts "
            "from.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print every change and save nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        self.is_dry_run = options["dry_run"]
        self.counts: dict[str, Counter[str]] = defaultdict(Counter)
        file = NAMES if options["names"] else CORRECTIONS
        self.data = json.loads(file.read_text(encoding="utf-8"))
        try:
            with transaction.atomic():
                if options["rename"]:
                    self._rename(rows=self.data["rename"])
                elif options["names"]:
                    self._correct_all_texts()
                else:
                    self._correct_pieces()
        except BusinessError as exc:
            raise CommandError(f"{' '.join(exc.messages)} Nothing was saved.") from exc
        changed = sum(counts[CHANGED] for counts in self.counts.values())
        if changed and options["pieces"] and not self.is_dry_run:
            count_pages()
        for section, counts in self.counts.items():
            parts = ", ".join(f"{counts[name]} {name}" for name in OUTCOMES)
            self.stdout.write(self.style.SUCCESS(f"{section}: {parts}."))
        if self.is_dry_run:
            self.stdout.write("Dry run: nothing was saved.")

    @cached_property
    def variants(self) -> dict[str, ProductVariant]:
        """Every variant the file names, by SKU."""
        skus = {
            row[key]
            for section in PIECE_SECTIONS
            for row in self.data.get(section, [])
            for key in ("sku", "replaced_by")
            if key in row
        }
        return {
            variant.sku: variant
            for variant in ProductVariant.objects.filter(sku__in=skus)
        }

    def _rename(self, *, rows: Row) -> None:
        """Rename the filter value, its collection, tag and search entry."""
        row = rows["value"]
        value = self._find_renamed(
            label="Filter value",
            rows=AttributeValue.objects.filter(attribute__slug=row["attribute"]),
            field="slug",
            change=row["slug"],
        )
        if value is not None:
            value.slug = row["slug"]["to"]
            value.name = row["name"]
            value.save(update_fields=["slug", "name", "last_updated_at"])
            update_search_vectors_of(value=value)
        row = rows["collection"]
        collection = self._find_renamed(
            label="Collection",
            rows=Collection.objects.all(),
            field="slug",
            change=row["slug"],
        )
        if collection is not None:
            collection.slug = row["slug"]["to"]
            collection.name = row["name"]
            collection.save(update_fields=["slug", "name", "last_updated_at"])
            remember_slug(row=collection, old_slug=row["slug"]["from"])
        row = rows["search_entry"]
        entry = self._find_renamed(
            label="Search entry",
            rows=SearchEntry.objects.all(),
            field="name",
            change=row["name"],
        )
        if entry is not None:
            entry.name = row["name"]["to"]
            entry.save(update_fields=["name", "last_updated_at"])
        self._rename_tag(row=rows["tag"])

    def _find_renamed[T: Model](
        self, *, label: str, rows: QuerySet[T], field: str, change: Row
    ) -> T | None:
        """Return the row to rename, or None when there is nothing to write.

        Raises:
            CommandError: when a row with the new name exists beside the old one.
        """
        old = rows.filter(**{field: change["from"]}).first()
        has_new = rows.filter(**{field: change["to"]}).exists()
        if old is not None and has_new:
            raise CommandError(
                f"{label} {change['to']} exists beside {change['from']}, because a "
                "seed command or a push ran before --rename. Nothing was saved."
            )
        if old is None:
            self._count(section=label, outcome=RIGHT if has_new else MISSING)
            return None
        self._say_change(section=label, label=label, change=change)
        return None if self.is_dry_run else old

    def _rename_tag(self, *, row: Row) -> None:
        """Move the products of the old tag to the new one, and delete the old."""
        tags = Tag.objects.filter(kind=row["kind"], slug=row["slug"])
        if not tags:
            has_new = Tag.objects.filter(kind=row["kind"], name=row["name"]).exists()
            self._count(section="Tag", outcome=RIGHT if has_new else MISSING)
            return
        self._say_change(
            section="Tag", label="Tag", change={"from": row["slug"], "to": row["name"]}
        )
        if not self.is_dry_run:
            merge_tags(tags=tags, kind=row["kind"], name=row["name"])

    def _correct_pieces(self) -> None:
        """Correct every section of the file that is about pieces."""
        self._correct_all_texts()
        for row in self.data["weights"]:
            self._correct_weight(row=row)
        for row in self.data["sizes"]:
            self._correct_sizes(row=row)
        for row in self.data["filing"]:
            self._correct_filing(row=row)
        for row in self.data["unpublish"]:
            self._unpublish(row=row)
        for row in self.data["photos"]:
            self._replace_photo(row=row)

    def _correct_all_texts(self) -> None:
        """Correct the texts of every piece of the file, and find it by the new ones."""
        written = [
            product.pk
            for row in self.data["pieces"]
            if (product := self._correct_texts(row=row)) is not None
        ]
        update_search_vectors(products=Product.objects.filter(pk__in=written))

    def _correct_texts(self, *, row: Row) -> Product | None:
        """Correct a piece's name, family, address and texts; return it if written."""
        variant = self._variant(section="Texts", sku=row["sku"])
        if variant is None:
            return None
        product = Product.objects.select_for_update().get(pk=variant.product_id)
        old_slug = product.slug
        fields = []
        for field in TEXT_FIELDS:
            if field not in row:
                continue
            if field == "slug" and (
                self._is_named_otherwise(product=product, row=row)
                or self._is_taken(product=product, row=row)
            ):
                continue
            if self._settle(
                section=field.capitalize(),
                label=f"{row['sku']} {field}",
                current=getattr(product, field),
                change=row[field],
            ):
                setattr(product, field, row[field]["to"])
                fields.append(field)
        if "long_description" in row and self._replace_passage(
            product=product, row=row
        ):
            fields.append("long_description")
        if "alt" in row:
            self._correct_alt(product=product, row=row)
        if not fields:
            return None
        product.save(update_fields=[*fields, "last_updated_at"])
        remember_slug(row=product, old_slug=old_slug)
        return product

    def _is_named_otherwise(self, *, product: Product, row: Row) -> bool:
        """Return whether a name edited since keeps its address, and say so."""
        names = row.get("name")
        if names is None or product.name in names.values():
            return False
        self._count(section="Slug", outcome=KEPT)
        self._warn(f"{row['sku']} slug: kept with the name {product.name}")
        return True

    def _is_taken(self, *, product: Product, row: Row) -> bool:
        """Return whether another piece has or had the new address, and say so."""
        slug = row["slug"]["to"]
        others = Product.objects.exclude(pk=product.pk)
        if find_by_slug(rows=others, slug=slug) is None:
            return False
        self._count(section="Slug", outcome=KEPT)
        self._warn(f"{row['sku']} slug: kept, {slug} leads to another piece")
        return True

    def _replace_passage(self, *, product: Product, row: Row) -> bool:
        """Replace one passage of the long description; return whether it changed."""
        change = row["long_description"]
        text = product.long_description
        current = next(
            (part for part in (change["from"], change["to"]) if part in text), text
        )
        if not self._settle(
            section="Long description",
            label=f"{row['sku']} long description",
            current=current,
            change=change,
        ):
            return False
        product.long_description = text.replace(change["from"], change["to"])
        return True

    def _correct_alt(self, *, product: Product, row: Row) -> None:
        """Correct the alt text of the photo that has the old one."""
        images = ProductImage.objects.filter(product=product)
        alts = list(images.values_list("alt", flat=True))
        known = [alt for alt in alts if alt in row["alt"].values()]
        if self._settle(
            section="Alt text",
            label=f"{row['sku']} alt text",
            current=known[0] if known else ", ".join(alts),
            change=row["alt"],
        ):
            images.filter(alt=row["alt"]["from"]).update(
                alt=row["alt"]["to"], last_updated_at=timezone.now()
            )

    def _correct_weight(self, *, row: Row) -> None:
        """Give a piece the weight on file for its twin."""
        variant = self._variant(section="Weight", sku=row["sku"])
        if variant is not None and self._settle(
            section="Weight",
            label=f"{row['sku']} weight in grams",
            current=variant.weight_grams,
            change=row["grams"],
        ):
            set_variant_weight(variant=variant, weight_grams=row["grams"]["to"])

    def _correct_sizes(self, *, row: Row) -> None:
        """Give a piece the sizes its supplier item has."""
        variant = self._variant(section="Size", sku=row["sku"])
        if variant is None:
            return
        fields = [
            field
            for field in SIZE_FIELDS
            if field in row
            and self._settle(
                section="Size",
                label=f"{row['sku']} {field}",
                current=getattr(variant, field),
                change=row[field],
            )
        ]
        for field in fields:
            setattr(variant, field, row[field]["to"])
        if fields:
            variant.save(update_fields=[*fields, "last_updated_at"])

    def _correct_filing(self, *, row: Row) -> None:
        """Give a piece a filter value, in place of another when the row names one.

        Raises:
            CommandError: when the value does not exist yet.
        """
        variant = self._variant(section="Filing", sku=row["sku"])
        if variant is None:
            return
        product = Product.objects.get(pk=variant.product_id)
        values = list(product.attribute_values.select_related("attribute"))
        slugs = {
            value.slug for value in values if value.attribute.slug == row["attribute"]
        }
        label = f"{row['sku']} {row['attribute']}"
        old = row.get("from")
        if row["to"] in slugs and old not in slugs:
            self._count(section="Filing", outcome=RIGHT)
            return
        if old is not None and old not in slugs:
            self._count(section="Filing", outcome=KEPT)
            self._warn(f"{label}: {KEPT}, it is {', '.join(sorted(slugs)) or 'empty'}")
            return
        value = AttributeValue.objects.filter(
            attribute__slug=row["attribute"], slug=row["to"]
        ).first()
        if value is None and not self.is_dry_run:
            raise CommandError(
                f"There is no {row['attribute']} {row['to']}. Run seed_catalog "
                "--update first; nothing was saved."
            )
        self._say_change(
            section="Filing", label=label, change={"from": old or "-", "to": row["to"]}
        )
        if value is None or self.is_dry_run:
            return
        kept = [
            other
            for other in values
            if (other.attribute.slug, other.slug) != (row["attribute"], old)
        ]
        set_product_attribute_values(product=product, values={*kept, value})
        Product.objects.filter(pk=product.pk).update(last_updated_at=timezone.now())

    def _unpublish(self, *, row: Row) -> None:
        """Take a piece off the shop while it has the name the file knows.

        Its address then leads to the piece the row names under "replaced_by", also
        when it was off the shop already.
        """
        variant = self._variant(section="Unpublished", sku=row["sku"])
        if variant is None:
            return
        product = Product.objects.get(pk=variant.product_id)
        successor = None
        if "replaced_by" in row:
            kept = self._variant(section="Unpublished", sku=row["replaced_by"])
            if kept is None:
                return
            successor = Product.objects.get(pk=kept.product_id)
        is_led = successor is None or product.replaced_by_id == successor.pk
        if not product.is_published and is_led:
            self._count(section="Unpublished", outcome=RIGHT)
            return
        if product.is_published and product.name != row["name"]:
            self._count(section="Unpublished", outcome=KEPT)
            self._warn(f"{row['sku']}: {KEPT}, its name is {product.name}")
            return
        state = "unpublished"
        if successor is not None:
            state = f"{state}, leads to {row['replaced_by']} {successor.name}"
        self._say_change(
            section="Unpublished",
            label=f"{row['sku']} {product.name}",
            change={
                "from": "published" if product.is_published else "unpublished",
                "to": state,
            },
        )
        if not self.is_dry_run:
            unpublish_product(product=product, replaced_by=successor)

    def _replace_photo(self, *, row: Row) -> None:
        """Show the corrected copy of a photo, under the same name everywhere.

        The replaced file stays in storage. Both sides of a push then name the same
        file, so a push does not see an edit.
        """
        variant = self._variant(section="Photo", sku=row["sku"])
        if variant is None:
            return
        images = ProductImage.objects.filter(product_id=variant.product_id)
        change = row["image"]
        image = images.filter(image__in=change.values()).first() or images.first()
        if image is None:
            self._count(section="Photo", outcome=MISSING)
            return
        if not self._settle(
            section="Photo",
            label=f"{row['sku']} photo",
            current=image.image.name,
            change=change,
        ):
            return
        name = change["to"]
        store_photo(name=name, content=(PHOTOS / Path(name).name).read_bytes())
        image.image = name
        generate_renditions(instance=image)
        images.filter(pk=image.pk).update(image=name, last_updated_at=timezone.now())

    def _variant(self, *, section: str, sku: str) -> ProductVariant | None:
        """Return the variant with the SKU, or say that there is none."""
        variant = self.variants.get(sku)
        if variant is None:
            self._count(section=section, outcome=MISSING)
            self._warn(f"{sku}: {MISSING}")
        return variant

    def _settle(self, *, section: str, label: str, current: Any, change: Row) -> bool:
        """Say and count what becomes of a value; return whether to write the new one.

        Args:
            current: The value as it is now.
            change: The known old value under "from" and the new one under "to".
        """
        if current == change["to"]:
            self._count(section=section, outcome=RIGHT)
            return False
        if current != change["from"]:
            self._count(section=section, outcome=KEPT)
            self._warn(f"{label}: {KEPT}, it is {current}")
            return False
        self._say_change(section=section, label=label, change=change)
        return not self.is_dry_run

    def _say_change(self, *, section: str, label: str, change: Row) -> None:
        self._count(section=section, outcome=CHANGED)
        old, new = (_shown(change[key]) for key in ("from", "to"))
        self.stdout.write(f"{label}: {old} → {new}")

    def _count(self, *, section: str, outcome: str) -> None:
        self.counts[section][outcome] += 1

    def _warn(self, text: str) -> None:
        self.stdout.write(self.style.WARNING(text))


def _shown(value: Any) -> str:
    """Return a value as the list of changes prints it."""
    return "(empty)" if value in (None, "") else str(value).strip()
