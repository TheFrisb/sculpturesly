import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from io import BytesIO
from itertools import groupby
from pathlib import Path
from textwrap import indent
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
    TEXTS_INSTRUCTIONS,
)
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductImage,
    ProductVariant,
)
from catalog.selectors import (
    get_category_path,
    get_default_variant,
    list_product_attributes,
)
from tagging.selectors import MODEL_KINDS, get_tag_vocabulary

NONE = "none"
CATEGORY = "category"
PHOTO_EDGE = 1024
FACT_EXAMPLES = 5
VOCABULARY_LIMIT = 60
BRIEFS = Path(__file__).resolve().parent / "seed" / "briefs.json"
NEIGHBOURS = 6
OPENING_WORDS = 8
RECENT_ENDINGS = 24
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True, slots=True)
class OfferedCategory:
    """A category the provider may pick, with the categories above it, highest first."""

    category: Category
    above: list[Category]

    @property
    def path(self) -> str:
        """The names from the theme down to the category."""
        return " > ".join(category.name for category in [*self.above, self.category])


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
class Brief:
    """What ai/seed/briefs.json holds about a piece for the writer of its texts.

    lead is the phrase its page should be found by, also other phrases people search
    for it with, and angle one of the angles of ai.prompts.ANGLES. Any of them can be
    empty.
    """

    lead: str = ""
    also: tuple[str, ...] = ()
    details: tuple[str, ...] = ()
    background: str = ""
    place: str = ""
    avoid: str = ""
    angle: str = ""


@dataclass(frozen=True, slots=True)
class TextsRequest(Request):
    """The question that gets a product new texts and nothing else."""

    image: ProductImage
    brief: Brief


@dataclass(frozen=True, slots=True)
class TagRequest(Request):
    """The question that gets a product its tags, one list per kind of MODEL_KINDS."""


def get_copy_request(*, product: Product) -> CopyRequest:
    """Build the question that gets a product its written copy.

    The provider sees the product's first cut-out photo, or its first photo when
    none is a cut-out, as it was before any enlarging and at most PHOTO_EDGE pixels
    on its longer side. It may pick an active category that has no subcategories
    and, per product attribute of the product type, values the attribute already
    has when it is filterable, or free text when it is not. The instructions and
    the schema are the same for every product of a product type.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = _first_photo(product=product)
    variant = get_default_variant(product=product)
    categories = _categories()
    attributes = list_product_attributes(product_type_id=product.product_type_id)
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
        categories={row.category.slug: row.category for row in categories},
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
        parts: CATEGORY and the slugs of filterable attributes. A slug that is not
            a filterable product attribute of the product type is left out.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = _first_photo(product=product)
    variant = get_default_variant(product=product)
    categories = _categories() if CATEGORY in parts else []
    attributes = [
        attribute
        for attribute in list_product_attributes(
            product_type_id=product.product_type_id
        )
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
        categories={row.category.slug: row.category for row in categories},
        attributes=attributes,
        choices=choices,
    )


def get_texts_request(*, product: Product) -> TextsRequest:
    """Build the question that gets a product new descriptions and a new alt text.

    The provider sees the photo and the names get_copy_request shows, what the product
    has on file, its brief when there is one, how the texts of the NEIGHBOURS products
    of its category that were saved last begin, and how the RECENT_ENDINGS texts saved
    last in the whole shop end. The instructions are the same for every product.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = _first_photo(product=product)
    variant = get_default_variant(product=product)
    sku = variant.sku if variant else ""
    brief = _briefs().get(sku, Brief())
    return TextsRequest(
        product=product,
        image=image,
        brief=brief,
        sku=sku,
        instructions=TEXTS_INSTRUCTIONS,
        prompt="\n".join(
            [
                *_facts(product=product, image=image, variant=variant),
                *_filing(product=product),
                *_brief_lines(
                    brief=brief,
                    openings=_openings(product=product),
                    endings=_endings(product=product),
                ),
            ]
        ),
        photo=_photo(image=image),
        schema=_object(
            {
                "description": {"type": "string"},
                "long_description": {"type": "string"},
                "alt": {"type": "string"},
            }
        ),
    )


def get_tag_request(*, product: Product) -> TagRequest:
    """Build the question that gets a product its tags.

    The provider sees the photo and the names get_copy_request shows, what the
    product has on file, and the VOCABULARY_LIMIT most used tags of each kind, which
    sit in the prompt so that the instructions are the same for every product.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        OSError: when the stored file is missing or is not an image.
    """
    image = _first_photo(product=product)
    variant = get_default_variant(product=product)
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


@cache
def _briefs() -> dict[str, Brief]:
    """Return the briefs of ai/seed/briefs.json by SKU; none without the file."""
    if not BRIEFS.exists():
        return {}
    rows = json.loads(BRIEFS.read_text(encoding="utf-8"))
    return {
        sku: Brief(
            lead=row.get("lead", ""),
            also=tuple(row.get("also", [])),
            details=tuple(row.get("details", [])),
            background=row.get("background", ""),
            place=row.get("place", ""),
            avoid=row.get("avoid", ""),
            angle=row.get("angle", ""),
        )
        for sku, row in rows.items()
    }


def _brief_lines(*, brief: Brief, openings: list[str], endings: list[str]) -> list[str]:
    """Return the brief under its heading, leaving out what it does not hold."""
    rows = (
        ("Lead phrase", brief.lead),
        ("Also searched", "; ".join(brief.also)),
        ("Angle", brief.angle),
        ("Details", "; ".join(brief.details)),
        ("Background", brief.background),
        ("Place", brief.place),
        ("Do not claim", brief.avoid),
        ("Similar pieces already begin with", " / ".join(openings)),
        ("The latest texts end with", " / ".join(endings)),
    )
    lines = [f"{label}: {text}" for label, text in rows if text]
    return ["", "Brief", *lines] if lines else []


def _openings(*, product: Product) -> list[str]:
    """Return the first words of the texts saved last in the product's category."""
    texts = (
        Product.objects.filter(category_id=product.category_id, is_published=True)
        .exclude(pk=product.pk)
        .exclude(long_description="")
        .order_by("-last_updated_at", "pk")
        .values_list("long_description", flat=True)[:NEIGHBOURS]
    )
    return [" ".join(text.split()[:OPENING_WORDS]) for text in texts]


def _endings(*, product: Product) -> list[str]:
    """Return the last sentences of the texts saved last, whatever the category."""
    texts = (
        Product.objects.filter(is_published=True)
        .exclude(pk=product.pk)
        .exclude(long_description="")
        .order_by("-last_updated_at", "pk")
        .values_list("long_description", flat=True)[:RECENT_ENDINGS]
    )
    return [SENTENCE_END.split(text.strip())[-1] for text in texts]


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


def _choices(*, attributes: list[Attribute]) -> dict[str, dict[str, AttributeValue]]:
    """Return the values of each filterable attribute that has any, by slug."""
    choices = {
        attribute.slug: {value.slug: value for value in attribute.values.all()}
        for attribute in attributes
        if attribute.is_filterable
    }
    return {slug: values for slug, values in choices.items() if values}


def _categories() -> list[OfferedCategory]:
    """Return each active category without active subcategories, ordered by its path."""
    active = {
        category.pk: category for category in Category.objects.filter(is_active=True)
    }
    parents = {category.parent_id for category in active.values()}
    offered = []
    for category in active.values():
        if category.pk in parents:
            continue
        above = []
        parent_id = category.parent_id
        while parent_id in active:
            above.append(active[parent_id])
            parent_id = active[parent_id].parent_id
        if parent_id is None:
            offered.append(OfferedCategory(category=category, above=above[::-1]))
    return sorted(offered, key=lambda row: row.path)


def _instructions(
    *,
    rules: str,
    categories: list[OfferedCategory],
    attributes: list[Attribute],
    choices: dict[str, dict[str, AttributeValue]],
) -> str:
    """Return the standing rules followed by the categories and attributes offered.

    A list that is empty gets no heading.
    """
    lines = [rules]
    if categories:
        lines.append("Categories, as slug: name")
        lines += _category_lines(categories=categories)
        lines.append(f"- {NONE}: no category clearly fits")
        lines.append("")
    if attributes:
        lines.append("Attributes")
    for attribute in attributes:
        if attribute.slug in choices:
            lines += _list_lines(
                attribute=attribute, values=choices[attribute.slug].values()
            )
        elif not attribute.is_filterable:
            examples = "; ".join(
                AttributeValue.objects.filter(attribute=attribute)
                .order_by("pk")
                .values_list("name", flat=True)[:FACT_EXAMPLES]
            )
            note = f", for example: {examples}" if examples else ""
            lines.append(f"- {attribute.slug} ({attribute.name}; free text){note}")
    return "\n".join(lines)


def _category_lines(*, categories: list[OfferedCategory]) -> list[str]:
    """Return a line for each category with its rule, or its description without one.

    The rule of a category above them stands before the first category it holds.
    """
    lines = []
    explained = set()
    for row in categories:
        for theme in row.above:
            if theme.rule and theme.pk not in explained:
                explained.add(theme.pk)
                lines.append(f"{theme.name}\n{indent(theme.rule.strip(), '  ')}")
        category = row.category
        note = f" ({category.description})" if category.description else ""
        if category.rule:
            note = f". {_one_line(category.rule)}"
        lines.append(f"- {category.slug}: {row.path}{note}")
    return lines


def _list_lines(*, attribute: Attribute, values: Iterable[AttributeValue]) -> list[str]:
    """Return the lines that offer a list: its rule, then its values by group.

    The values of a group share a line, unless one of them has a rule. A list without
    rules and groups fits on one line.
    """
    many = attribute.input_type == Attribute.InputType.MULTISELECT
    how = "any that apply" if many else f"one, or {NONE}"
    head = f"- {attribute.slug} ({attribute.name}; {how}):"
    lines = []
    for group, members in groupby(values, key=lambda value: value.group):
        offered = {f"{value.slug} = {value.name}": value.rule for value in members}
        if any(offered.values()):
            lines += [f"  {group}"] if group else []
            lines += [
                f"  - {choice}: {_one_line(rule)}" if rule else f"  - {choice}"
                for choice, rule in offered.items()
            ]
        else:
            lines.append(f"  {f'{group}: ' if group else ''}{'; '.join(offered)}")
    if attribute.rule:
        return [f"{head} {_one_line(attribute.rule)}", *lines]
    if len(lines) == 1:
        return [f"{head} {lines[0].strip()}"]
    return [head, *lines]


def _one_line(text: str) -> str:
    """Return the text with its line breaks and double spaces taken out."""
    return " ".join(text.split())


def _category_schema(*, categories: list[OfferedCategory]) -> dict[str, Any]:
    """Return the schema of a category answer: an offered slug or NONE."""
    return {
        "type": "string",
        "enum": [*(row.category.slug for row in categories), NONE],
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
        without: Parts to leave out: CATEGORY and attribute slugs.
    """
    lines = []
    category = product.category
    if category is not None and CATEGORY not in without:
        path = " > ".join(step.name for step in get_category_path(category=category))
        lines.append(f"Category on file: {category.slug} ({path})")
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
