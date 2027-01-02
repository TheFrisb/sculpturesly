import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.db.models import Q

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    CollectionLine,
    CollectionLineCategory,
    CollectionLineValue,
    CollectionProduct,
    Product,
    ProductVariant,
)
from catalog.services import check_collection_parent, check_collection_target
from common.commands import (
    find_seeded,
    find_seeded_page,
    get_seeded,
    rename_seeded_page,
)
from common.exceptions import BusinessError
from content.models import Room
from discovery.services import count_pages

COLLECTIONS = Path(__file__).resolve().parents[2] / "seed" / "collections.json"
GROUP_FIELDS = ("name", "menu_line", "all_label", "heading", "seo_title", "description")
COLLECTION_FIELDS = (
    "name",
    "short_name",
    "section",
    "short_line",
    "menu_line",
    "all_label",
    "heading",
    "seo_title",
    "description",
    "long_text",
)

type Row = dict[str, Any]


class Command(BaseCommand):
    help = (
        "Create the index pages and the collections as discovery/seed/"
        "collections.json lists them, leave the pieces it names out of collections, "
        "lead the rooms of the home page to the collections of their name, and count "
        "the pieces of every page. Run seed_catalog first. Index pages and "
        "collections that already exist are left as they are, unless --update says "
        "otherwise."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--update",
            action="store_true",
            help="Also bring the index pages and collections that exist to what the "
            "file says: their texts, places and links, the lines of a collection and "
            "its pinned pieces. One whose slug the file lists among its former_slugs "
            "gets the new one, and the old address redirects. A text the file leaves "
            "out is emptied. Other slugs and photos stay, as do collections the file "
            "does not list.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        data = json.loads(COLLECTIONS.read_text(encoding="utf-8"))
        with transaction.atomic():
            self._seed_groups(rows=data["groups"], update=options["update"])
            self._seed_collections(rows=data["collections"], update=options["update"])
            self._link_groups(rows=data["groups"], update=options["update"])
            self._leave_out(skus=data["left_out"])
            self._link_rooms()
        count_pages()
        pages = Collection.objects.filter(is_published=True)
        waiting = ", ".join(pages.filter(is_open=False).values_list("name", flat=True))
        self._say(f"Collections in the menus: {pages.filter(is_open=True).count()}.")
        if waiting:
            self._warn(f"Too few pieces in stock for the menus: {waiting}.")

    def _seed_groups(self, *, rows: list[Row], update: bool) -> None:
        """Create the missing index pages, and with update settle the others."""
        for order, row in enumerate(rows):
            fields = {
                "attribute": find_seeded(Attribute, slug=row.get("filter")),
                "sortable_order": order,
                **{name: row.get(name, "") for name in GROUP_FIELDS},
            }
            _seed(CollectionGroup, row=row, fields=fields, update=update)

    def _seed_collections(self, *, rows: list[Row], update: bool) -> None:
        """Create the missing collections, and with update settle the others.

        What a collection holds and leads to is set once all of them exist, as they
        lead to one another.
        """
        written = []
        for order, row in enumerate(rows):
            fields = {
                "group": find_seeded(CollectionGroup, slug=row.get("group")),
                "is_in_menu": row.get("in_menu", False),
                "home_order": row.get("home_order"),
                "sortable_order": order,
                **{name: row.get(name, "") for name in COLLECTION_FIELDS},
            }
            collection, is_written = _seed(
                Collection, row=row, fields=fields, update=update
            )
            if is_written:
                written.append((collection, row))
        for collection, row in written:
            self._fill(collection=collection, row=row)
        _check_links(pks=[collection.pk for collection, _ in written])
        self._say(f"Collections written: {len(written)}.")

    def _fill(self, *, collection: Collection, row: Row) -> None:
        """Set what a collection holds, where it stands and what it leads to."""
        collection.theme = find_seeded(Category, slug=row.get("theme"))
        collection.parent = find_seeded(Collection, slug=row.get("parent"))
        collection.opens_category = find_seeded(
            Category, slug=row.get("opens_category")
        )
        collection.opens_collection = find_seeded(
            Collection, slug=row.get("opens_collection")
        )
        collection.is_published = True
        collection.save()
        collection.listed_in.set(
            [get_seeded(Category, slug=slug) for slug in row.get("listed_in", [])]
        )
        collection.lines.all().delete()
        for order, line in enumerate(row["lines"]):
            self._add_line(collection=collection, row=line, order=order)
        skus = row.get("pinned", [])
        products = self._products(skus=skus)
        collection.products.clear()
        CollectionProduct.objects.bulk_create(
            CollectionProduct(
                collection=collection, product=products[sku], sortable_order=order
            )
            for order, sku in enumerate(skus)
            if sku in products
        )

    def _add_line(self, *, collection: Collection, row: Row, order: int) -> None:
        """Add a line: categories, a price, a size, two switches and filter values."""
        row = dict(row)
        price, size = row.pop("price_eur", {}), row.pop("size_cm", {})
        categories = row.pop("category", [])
        line = CollectionLine.objects.create(
            collection=collection,
            sortable_order=order,
            price_from=price.get("from"),
            price_below=price.get("below"),
            size_from_cm=size.get("from"),
            size_below_cm=size.get("below"),
            is_in_stock=row.pop("in_stock", False),
            is_parcel=row.pop("parcel", False),
        )
        CollectionLineCategory.objects.bulk_create(
            CollectionLineCategory(line=line, category=get_seeded(Category, slug=slug))
            for slug in categories
        )
        CollectionLineValue.objects.bulk_create(
            CollectionLineValue(
                line=line,
                value=get_seeded(AttributeValue, slug=slug, attribute__slug=name),
            )
            for name, slugs in row.items()
            for slug in slugs
        )

    def _link_groups(self, *, rows: list[Row], update: bool) -> None:
        """Set the collection that an index page lists, where it has none yet.

        With update, one that has another gets the one of the file.
        """
        for row in rows:
            group = get_seeded(CollectionGroup, slug=row["slug"])
            if update or group.listed_collection is None:
                group.listed_collection = find_seeded(Collection, slug=row.get("lists"))
                group.save(update_fields=["listed_collection", "last_updated_at"])

    def _leave_out(self, *, skus: list[str]) -> None:
        """Leave the products with these SKUs out of every collection."""
        products = self._products(skus=skus)
        Product.objects.filter(
            pk__in=[product.pk for product in products.values()],
            is_out_of_collections=False,
        ).update(is_out_of_collections=True)
        self._say(f"Pieces left out of collections: {len(products)}.")

    def _link_rooms(self) -> None:
        """Lead each home page room without a collection to the one of its name."""
        for room in Room.objects.filter(collection=None):
            collection = Collection.objects.filter(
                Q(name__iexact=room.title) | Q(short_name__iexact=room.title)
            ).first()
            if collection is not None:
                room.collection = collection
                room.save(update_fields=["collection", "last_updated_at"])

    def _products(self, *, skus: list[str]) -> dict[str, Product]:
        """Return the products by SKU, and tell which SKUs are not in the catalogue."""
        variants = ProductVariant.objects.filter(sku__in=skus).select_related("product")
        products = {variant.sku: variant.product for variant in variants}
        missing = [sku for sku in skus if sku not in products]
        if missing:
            self._warn(f"Not in the catalogue: {', '.join(missing)}.")
        return products

    def _say(self, text: str) -> None:
        self.stdout.write(self.style.SUCCESS(text))

    def _warn(self, text: str) -> None:
        self.stdout.write(self.style.WARNING(text))


def _check_links(*, pks: list[int]) -> None:
    """Check what the collections with these ids belong to and lead to.

    Raises:
        CommandError: when one would belong to itself, or lead to one that leads on.
    """
    links = ("parent", "opens_category", "opens_collection")
    for row in Collection.objects.filter(pk__in=pks).select_related(*links):
        try:
            check_collection_parent(collection=row, parent=row.parent)
            check_collection_target(
                collection=row, target=row.opens_category or row.opens_collection
            )
        except BusinessError as exc:
            raise CommandError(f"{' '.join(exc.messages)} Nothing was saved.") from exc


def _seed(
    model: Any, *, row: Row, fields: dict[str, Any], update: bool
) -> tuple[Any, bool]:
    """Return the page of a row, made or brought to fields, and whether it was.

    A page that has a former slug of the row is the same page, and takes the new slug
    with update. One that got another slug in the admin keeps it.
    """
    slug, former = row["slug"], row.get("former_slugs", [])
    page = find_seeded_page(model=model, slug=slug, former_slugs=former)
    if page is None:
        return model.objects.create(slug=slug, **fields), True
    if not update:
        return page, False
    rename_seeded_page(page=page, slug=slug, former_slugs=former)
    for name, value in fields.items():
        setattr(page, name, value)
    page.save()
    return page, True
