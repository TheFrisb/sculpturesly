from decimal import Decimal

from catalog.models import Product, ProductType, ProductVariant


def make_product(name: str, **fields: object) -> Product:
    """Create a published product; fields override its values."""
    product_type, _ = ProductType.objects.get_or_create(name="T", slug="t")
    values = {"slug": name.lower().replace(" ", "-"), "is_published": True}
    return Product.objects.create(
        name=name, product_type=product_type, **{**values, **fields}
    )


def make_piece(name: str, **fields: object) -> Product:
    """Create a product with a default variant of 100 EUR, its slug as the SKU."""
    product = make_product(name, **fields)
    ProductVariant.objects.create(
        product=product,
        sku=product.slug,
        price=Decimal(100),
        weight_grams=1000,
        is_default=True,
    )
    return product
