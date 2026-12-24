from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from django.utils.text import slugify

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionLine,
    Product,
    ProductAttributeValue,
    ProductType,
    ProductVariant,
)


def make_product(name: str, **fields: Any) -> Product:
    """Create a published product; fields override its values."""
    product_type, _ = ProductType.objects.get_or_create(name="T", slug="t")
    values = {
        "slug": name.lower().replace(" ", "-"),
        "is_published": True,
        "product_type": product_type,
    }
    return Product.objects.create(name=name, **{**values, **fields})


def make_piece(
    name: str,
    *values: AttributeValue,
    price: int = 100,
    size_cm: int | None = None,
    **fields: Any,
) -> Product:
    """Create a product with filter values and a default variant, its slug as the SKU.

    Args:
        size_cm: The height of the variant, None to leave it unknown.
    """
    product = make_product(name, **fields)
    ProductVariant.objects.create(
        product=product,
        sku=product.slug,
        price=Decimal(price),
        weight_grams=1000,
        height_mm=None if size_cm is None else size_cm * 10,
        is_default=True,
    )
    for value in values:
        give(value, product)
    return product


def make_pieces(
    count: int, name: str, *values: AttributeValue, **fields: Any
) -> list[Product]:
    """Create count pieces as make_piece does, their names numbered from 0."""
    return [make_piece(f"{name} {n}", *values, **fields) for n in range(count)]


def keep_in_stock() -> None:
    """Let the products that make_product creates from here on never sell out."""
    ProductType.objects.update_or_create(
        slug="t", defaults={"name": "T", "is_shipping_required": False}
    )


def sell_out(*products: Product) -> None:
    """Turn products into ones that ship and that no supplier has in stock."""
    shipped, _ = ProductType.objects.get_or_create(name="S", slug="s")
    Product.objects.filter(pk__in=[product.pk for product in products]).update(
        product_type=shipped
    )


def make_filter(name: str, *values: str, **fields: Any) -> dict[str, AttributeValue]:
    """Create a filter with the named values and return these by slug."""
    defaults = {
        "slug": slugify(name),
        "input_type": Attribute.InputType.MULTISELECT,
        "sortable_order": Attribute.objects.count(),
    }
    attribute = Attribute.objects.create(name=name, **{**defaults, **fields})
    return {
        slugify(value): AttributeValue.objects.create(
            attribute=attribute, name=value, slug=slugify(value), sortable_order=order
        )
        for order, value in enumerate(values)
    }


def give(value: AttributeValue, *products: Product) -> None:
    """Give products a filter value."""
    ProductAttributeValue.objects.bulk_create(
        ProductAttributeValue(product=product, value=value) for product in products
    )


def make_category(name: str, **fields: Any) -> Category:
    """Create a category that stands in the menus; fields override its values."""
    values = {"slug": slugify(name), "is_open": True}
    return Category.objects.create(name=name, **{**values, **fields})


def make_collection(
    name: str, *lines: Iterable[AttributeValue | Category], **fields: Any
) -> Collection:
    """Create a published collection that stands in the menus.

    Args:
        lines: What each of its lines names; none leaves it to its pinned products.
    """
    values = {"slug": slugify(name), "is_published": True, "is_open": True}
    collection = Collection.objects.create(name=name, **{**values, **fields})
    for line in lines:
        add_line(collection, *line)
    return collection


def add_line(
    collection: Collection, *named: AttributeValue | Category, **fields: Any
) -> CollectionLine:
    """Add a line to a collection; fields set its price, size, stock and parcel."""
    line = CollectionLine.objects.create(collection=collection, **fields)
    line.categories.add(*(row for row in named if isinstance(row, Category)))
    line.values.add(*(row for row in named if isinstance(row, AttributeValue)))
    return line
