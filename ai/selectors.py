from dataclasses import dataclass
from io import BytesIO
from typing import Any

from PIL import Image

from ai.exceptions import ProductHasNoPhotoError
from ai.prompts import PRODUCT_INSTRUCTIONS
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductImage,
    ProductTypeAttribute,
    ProductVariant,
)

NONE = "none"
PHOTO_EDGE = 1024
FACT_EXAMPLES = 5


@dataclass(frozen=True, slots=True)
class CopyRequest:
    """What a text provider is asked about one product, and how its answer is read.

    categories and choices map the slugs the schema offers back to their rows:
    choices by attribute slug, then value slug. facts holds the attributes that are
    answered in free text, by slug.
    """

    product: Product
    image: ProductImage
    sku: str
    instructions: str
    prompt: str
    photo: bytes
    schema: dict[str, Any]
    categories: dict[str, Category]
    choices: dict[str, dict[str, AttributeValue]]
    facts: dict[str, Attribute]


def get_copy_request(*, product: Product) -> CopyRequest:
    """Build the question that gets a product its written copy.

    The provider sees the product's first cut-out photo, or its first photo when
    none is a cut-out, as it was before any enlarging and at most PHOTO_EDGE pixels
    on its longer side. It may pick an active category that has no subcategories
    and, per product attribute of the product type, values the attribute already
    has when it is filterable, or free text when it is not.

    Args:
        product: Product to describe.

    Returns:
        The request, the same for every product of a product type except its
        prompt and photo.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = (
        ProductImage.objects.filter(product=product)
        .order_by("is_styled", "sortable_order", "pk")
        .first()
    )
    if image is None:
        raise ProductHasNoPhotoError(product=product)
    variant = (
        ProductVariant.objects.filter(product=product)
        .order_by("-is_default", "sortable_order", "pk")
        .first()
    )
    categories = _categories()
    attributes = [
        assignment.attribute
        for assignment in ProductTypeAttribute.objects.filter(
            product_type_id=product.product_type_id,
            scope=ProductTypeAttribute.Scope.PRODUCT,
        )
        .select_related("attribute")
        .order_by("sortable_order", "pk")
    ]
    choices = {
        attribute.slug: {value.slug: value for value in attribute.values.all()}
        for attribute in attributes
        if attribute.is_filterable
    }
    choices = {slug: values for slug, values in choices.items() if values}
    facts = {
        attribute.slug: attribute
        for attribute in attributes
        if not attribute.is_filterable
    }
    return CopyRequest(
        product=product,
        image=image,
        sku=variant.sku if variant else "",
        instructions=_instructions(
            categories=categories, attributes=attributes, choices=choices
        ),
        prompt=_prompt(product=product, image=image, variant=variant),
        photo=_photo(image=image),
        schema=_schema(categories=categories, attributes=attributes, choices=choices),
        categories={category.slug: category for category, _ in categories},
        choices=choices,
        facts=facts,
    )


def _categories() -> list[tuple[Category, str]]:
    """Return each offered category with its path of names, ordered by that path."""
    active = {
        category.pk: category for category in Category.objects.filter(is_active=True)
    }
    parents = {category.parent_id for category in active.values()}
    offered = []
    for category in active.values():
        if category.pk in parents:
            continue
        names = [category.name]
        parent_id = category.parent_id
        while parent_id in active:
            names.append(active[parent_id].name)
            parent_id = active[parent_id].parent_id
        if parent_id is None:
            offered.append((category, " > ".join(reversed(names))))
    return sorted(offered, key=lambda row: row[1])


def _instructions(
    *,
    categories: list[tuple[Category, str]],
    attributes: list[Attribute],
    choices: dict[str, dict[str, AttributeValue]],
) -> str:
    """Return the standing rules followed by the categories and attributes offered."""
    lines = [PRODUCT_INSTRUCTIONS, "Categories, as slug: name"]
    for category, path in categories:
        note = f" ({category.description})" if category.description else ""
        lines.append(f"- {category.slug}: {path}{note}")
    lines.append(f"- {NONE}: no category clearly fits")
    lines.append("")
    lines.append("Attributes")
    for attribute in attributes:
        if attribute.slug in choices:
            many = attribute.input_type == Attribute.InputType.MULTISELECT
            values = "; ".join(
                f"{slug} = {value.name}"
                for slug, value in choices[attribute.slug].items()
            )
            how = "any that apply" if many else f"one, or {NONE}"
            lines.append(f"- {attribute.slug} ({attribute.name}; {how}): {values}")
        elif not attribute.is_filterable:
            examples = "; ".join(
                AttributeValue.objects.filter(attribute=attribute)
                .order_by("pk")
                .values_list("name", flat=True)[:FACT_EXAMPLES]
            )
            note = f", for example: {examples}" if examples else ""
            lines.append(f"- {attribute.slug} ({attribute.name}; free text){note}")
    return "\n".join(lines)


def _schema(
    *,
    categories: list[tuple[Category, str]],
    attributes: list[Attribute],
    choices: dict[str, dict[str, AttributeValue]],
) -> dict[str, Any]:
    """Return the JSON Schema of an answer: the facts first, then the copy."""
    parts: dict[str, Any] = {}
    for attribute in attributes:
        if attribute.slug in choices:
            slugs = list(choices[attribute.slug])
            if attribute.input_type == Attribute.InputType.MULTISELECT:
                parts[attribute.slug] = {
                    "type": "array",
                    "items": {"type": "string", "enum": slugs},
                }
            else:
                parts[attribute.slug] = {"type": "string", "enum": [*slugs, NONE]}
        elif not attribute.is_filterable:
            parts[attribute.slug] = {"type": "string"}
    properties: dict[str, Any] = {
        "category": {
            "type": "string",
            "enum": [*(category.slug for category, _ in categories), NONE],
        },
        "attributes": _object(parts),
        "name": {"type": "string"},
        "description": {"type": "string"},
        "long_description": {"type": "string"},
        "alt": {"type": "string"},
        "missing": {"type": "string"},
    }
    return _object(properties)


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    """Return an object schema that requires exactly the given properties."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _prompt(
    *, product: Product, image: ProductImage, variant: ProductVariant | None
) -> str:
    """Return what is on file for the product, one fact per line."""
    lines = []
    if product.original_name:
        lines.append(f"Name on file: {product.original_name}")
        if product.name != product.original_name:
            lines.append(f"Name in the shop, which stays: {product.name}")
    else:
        lines.append(f"Name on file: {product.name}")
        if image.alt and image.alt != product.name:
            lines.append(f"Earlier name: {image.alt}")
    if variant is not None:
        lines.append(f"SKU: {variant.sku}")
        sizes = [
            f"{label} {millimetres / 10:g} cm"
            for label, millimetres in (
                ("height", variant.height_mm),
                ("width", variant.width_mm),
                ("depth", variant.depth_mm),
            )
            if millimetres
        ]
        if sizes:
            lines.append(f"Size: {', '.join(sizes)}")
        if variant.weight_grams:
            lines.append(f"Weight: {variant.weight_grams / 1000:g} kg")
    if product.category_id:
        lines.append(f"Category on file: {product.category.slug}")
    for value in product.attribute_values.select_related("attribute"):
        lines.append(f"{value.attribute.name} on file: {value.name}")
    return "\n".join(lines)


def _photo(*, image: ProductImage) -> bytes:
    """Return the photo from before any enlarging as a JPEG within PHOTO_EDGE."""
    source = image.original or image.image
    with source.open("rb") as file, Image.open(file) as photo:
        pixels = photo.convert("RGB")
    pixels.thumbnail((PHOTO_EDGE, PHOTO_EDGE), Image.Resampling.LANCZOS)
    content = BytesIO()
    pixels.save(content, "JPEG", quality=85)
    return content.getvalue()
