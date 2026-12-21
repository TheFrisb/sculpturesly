from collections.abc import Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from PIL import Image

from ai.exceptions import ProductHasNoPhotoError
from ai.prompts import (
    ATTRIBUTE_FIELDS,
    CATEGORY_FIELD,
    FIELDS,
    FILING_INTRODUCTION,
    MISSING_FIELD,
    PRODUCT_INSTRUCTIONS,
    SOURCES,
    TAG_INSTRUCTIONS,
)
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductImage,
    ProductTypeAttribute,
    ProductVariant,
)
from tagging.selectors import MODEL_KINDS, get_tag_vocabulary

NONE = "none"
CATEGORY = "category"
PHOTO_EDGE = 1024
FACT_EXAMPLES = 5
VOCABULARY_LIMIT = 60


@dataclass(frozen=True, slots=True)
class Request:
    """What a text provider is asked about one product."""

    product: Product
    sku: str
    instructions: str
    prompt: str
    photo: bytes
    schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CopyRequest(Request):
    """The question that gets a product its copy, and how its answer is read.

    categories and choices map the slugs the schema offers back to their rows:
    choices by attribute slug, then value slug. facts holds the attributes that are
    answered in free text, by slug.
    """

    image: ProductImage
    categories: dict[str, Category]
    choices: dict[str, dict[str, AttributeValue]]
    facts: dict[str, Attribute]


@dataclass(frozen=True, slots=True)
class FilingRequest(Request):
    """The question that files a product again, and how its answer is read.

    categories is empty when the category is not asked. attributes holds the
    attributes that are asked and have values, and choices their values by
    attribute slug, then value slug.
    """

    categories: dict[str, Category]
    attributes: list[Attribute]
    choices: dict[str, dict[str, AttributeValue]]


@dataclass(frozen=True, slots=True)
class TagRequest(Request):
    """The question that gets a product its tags, one list per kind of MODEL_KINDS."""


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
    image = _first_photo(product=product)
    variant = _first_variant(product=product)
    categories = _categories()
    attributes = _product_attributes(product=product)
    choices = _choices(attributes=attributes)
    return CopyRequest(
        product=product,
        image=image,
        sku=variant.sku if variant else "",
        instructions=_instructions(
            rules=PRODUCT_INSTRUCTIONS,
            categories=categories,
            attributes=attributes,
            choices=choices,
        ),
        prompt="\n".join(
            [
                *_facts(product=product, image=image, variant=variant),
                *_filing(product=product),
            ]
        ),
        photo=_photo(image=image),
        schema=_object(
            {
                "category": _category_schema(categories=categories),
                "attributes": _attributes_schema(
                    attributes=attributes, choices=choices
                ),
                "name": {"type": "string"},
                "description": {"type": "string"},
                "long_description": {"type": "string"},
                "alt": {"type": "string"},
                "missing": {"type": "string"},
            }
        ),
        categories={category.slug: category for category, _ in categories},
        choices=choices,
        facts={
            attribute.slug: attribute
            for attribute in attributes
            if not attribute.is_filterable
        },
    )


def get_filing_request(*, product: Product, parts: Sequence[str]) -> FilingRequest:
    """Build the question that files a product again, whatever it has on file.

    The provider sees the photo and the names get_copy_request shows, and what the
    product has on file except the parts it is asked for, so that each of those is
    chosen afresh. It answers only what parts names.

    Args:
        product: Product to file.
        parts: CATEGORY and the slugs of filterable attributes. A slug that is not
            a filterable product attribute of the product type is left out.

    Returns:
        The request, the same for every product of a product type except its
        prompt and photo.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = _first_photo(product=product)
    variant = _first_variant(product=product)
    categories = _categories() if CATEGORY in parts else []
    attributes = [
        attribute
        for attribute in _product_attributes(product=product)
        if attribute.slug in parts and attribute.is_filterable
    ]
    choices = _choices(attributes=attributes)
    attributes = [attribute for attribute in attributes if attribute.slug in choices]
    properties: dict[str, Any] = {}
    if categories:
        properties["category"] = _category_schema(categories=categories)
    if choices:
        properties["attributes"] = _attributes_schema(
            attributes=attributes, choices=choices
        )
    return FilingRequest(
        product=product,
        sku=variant.sku if variant else "",
        instructions=_instructions(
            rules="".join(
                [
                    FILING_INTRODUCTION,
                    SOURCES,
                    "\n",
                    FIELDS,
                    CATEGORY_FIELD if categories else "",
                    ATTRIBUTE_FIELDS if choices else "",
                    MISSING_FIELD,
                ]
            ),
            categories=categories,
            attributes=attributes,
            choices=choices,
        ),
        prompt="\n".join(
            [
                *_facts(product=product, image=image, variant=variant),
                *_filing(product=product, without=parts),
            ]
        ),
        photo=_photo(image=image),
        schema=_object({**properties, "missing": {"type": "string"}}),
        categories={category.slug: category for category, _ in categories},
        attributes=attributes,
        choices=choices,
    )


def get_tag_request(*, product: Product) -> TagRequest:
    """Build the question that gets a product its tags.

    The provider sees the photo and the names get_copy_request shows, what the
    product has on file, and the VOCABULARY_LIMIT most used tags of each kind, which
    sit in the prompt so that the instructions are the same for every product.

    Args:
        product: Product to tag.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = _first_photo(product=product)
    variant = _first_variant(product=product)
    in_use = [
        f"- {vocabulary.kind}: {'; '.join(vocabulary.names)}"
        for vocabulary in get_tag_vocabulary(limit=VOCABULARY_LIMIT)
        if vocabulary.names
    ]
    return TagRequest(
        product=product,
        sku=variant.sku if variant else "",
        instructions=TAG_INSTRUCTIONS,
        prompt="\n".join(
            [
                *_facts(product=product, image=image, variant=variant),
                *_filing(product=product),
                *(["", "Tags in use", *in_use] if in_use else []),
            ]
        ),
        photo=_photo(image=image),
        schema=_object(
            {
                kind.value: {"type": "array", "items": {"type": "string"}}
                for kind in MODEL_KINDS
            }
        ),
    )


def _first_photo(*, product: Product) -> ProductImage:
    """Return the product's first cut-out photo, or its first photo.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
    """
    image = (
        ProductImage.objects.filter(product=product)
        .order_by("is_styled", "sortable_order", "pk")
        .first()
    )
    if image is None:
        raise ProductHasNoPhotoError(product=product)
    return image


def _first_variant(*, product: Product) -> ProductVariant | None:
    """Return the product's default variant, or its first one."""
    return (
        ProductVariant.objects.filter(product=product)
        .order_by("-is_default", "sortable_order", "pk")
        .first()
    )


def _product_attributes(*, product: Product) -> list[Attribute]:
    """Return the product attributes of the product's type, in their order."""
    return [
        assignment.attribute
        for assignment in ProductTypeAttribute.objects.filter(
            product_type_id=product.product_type_id,
            scope=ProductTypeAttribute.Scope.PRODUCT,
        )
        .select_related("attribute")
        .order_by("sortable_order", "pk")
    ]


def _choices(*, attributes: list[Attribute]) -> dict[str, dict[str, AttributeValue]]:
    """Return the values of each filterable attribute that has any, by slug."""
    choices = {
        attribute.slug: {value.slug: value for value in attribute.values.all()}
        for attribute in attributes
        if attribute.is_filterable
    }
    return {slug: values for slug, values in choices.items() if values}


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
    rules: str,
    categories: list[tuple[Category, str]],
    attributes: list[Attribute],
    choices: dict[str, dict[str, AttributeValue]],
) -> str:
    """Return the standing rules followed by the categories and attributes offered.

    A list that is empty gets no heading.
    """
    lines = [rules]
    if categories:
        lines.append("Categories, as slug: name")
        for category, path in categories:
            note = f" ({category.description})" if category.description else ""
            lines.append(f"- {category.slug}: {path}{note}")
        lines.append(f"- {NONE}: no category clearly fits")
        lines.append("")
    if attributes:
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


def _category_schema(*, categories: list[tuple[Category, str]]) -> dict[str, Any]:
    """Return the schema of a category answer: an offered slug or NONE."""
    return {
        "type": "string",
        "enum": [*(category.slug for category, _ in categories), NONE],
    }


def _attributes_schema(
    *, attributes: list[Attribute], choices: dict[str, dict[str, AttributeValue]]
) -> dict[str, Any]:
    """Return the schema of the attribute answers: a list, one value or free text."""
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
    return _object(parts)


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    """Return an object schema that requires exactly the given properties."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _facts(
    *, product: Product, image: ProductImage, variant: ProductVariant | None
) -> list[str]:
    """Return the product's names, SKU, size and weight, one per line."""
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
    return lines


def _filing(*, product: Product, without: Sequence[str] = ()) -> list[str]:
    """Return the category and attribute values the product has, one per line.

    Args:
        product: Product whose filing is listed.
        without: Parts to leave out: CATEGORY and attribute slugs.
    """
    lines = []
    category = product.category
    if category is not None and CATEGORY not in without:
        names = [category.name]
        if category.parent is not None:
            names.insert(0, category.parent.name)
        lines.append(f"Category on file: {category.slug} ({' > '.join(names)})")
    for value in product.attribute_values.select_related("attribute"):
        if value.attribute.slug not in without:
            lines.append(f"{value.attribute.name} on file: {value.name}")
    return lines


def _photo(*, image: ProductImage) -> bytes:
    """Return the photo from before any enlarging as a JPEG within PHOTO_EDGE."""
    source = image.original or image.image
    with source.open("rb") as file, Image.open(file) as photo:
        pixels = photo.convert("RGB")
    pixels.thumbnail((PHOTO_EDGE, PHOTO_EDGE), Image.Resampling.LANCZOS)
    content = BytesIO()
    pixels.save(content, "JPEG", quality=85)
    return content.getvalue()
