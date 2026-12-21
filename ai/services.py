from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.utils.text import slugify
from PIL import Image

from ai.exceptions import UnusableCopyError
from ai.providers import get_text_provider, get_upscale_provider
from ai.providers.base import TextAnswer
from ai.selectors import NONE, CopyRequest, FilingRequest, Request, TagRequest
from catalog.models import AttributeValue, Category, ProductImage
from catalog.services import ProductCopy, replace_product_image
from tagging.selectors import MODEL_KINDS

NAME_LIMIT = 120
TEXT_LIMIT = 255
LONG_TEXT_LIMIT = 1500
TAGS_PER_KIND = 5
TAG_WORDS = 4


@dataclass(frozen=True, slots=True)
class WrittenCopy:
    """Validated product copy with its token cost.

    missing is the provider's own text naming the categories and list values it
    needed but was not offered; empty when there were none.
    """

    copy: ProductCopy
    missing: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class ProductFiling:
    """Where a provider filed a product, with its token cost.

    category is None when no offered category fitted or none was asked. values
    holds the chosen values of the attributes that were asked. missing is as in
    WrittenCopy.
    """

    category: Category | None
    values: list[AttributeValue]
    missing: str
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class ProductTags:
    """The tags a provider gave a product, as (kind, name), with its token cost."""

    tags: list[tuple[str, str]]
    input_tokens: int
    output_tokens: int


def upscale_product_image(*, image: ProductImage, force: bool = False) -> ProductImage:
    """Enlarge a product photo with the configured provider and store the result.

    Always starts from the original file, so enlargements never compound. Skips an
    image whose source's longer side is at least settings.UPSCALE_LONG_EDGE.

    Args:
        image: Product photo to enlarge.
        force: Also process an image this provider already enlarged.

    Returns:
        The image, unchanged when skipped.

    Raises:
        UpscaleProviderError: when the provider fails.
        OSError: when the stored file is missing or is not an image.
    """
    provider = get_upscale_provider()
    if image.upscaler == provider.name and not force:
        return image
    source = image.original or image.image
    with source.open("rb") as file, Image.open(file) as photo:
        if max(photo.size) >= settings.UPSCALE_LONG_EDGE:
            return image
        pixels = photo.convert("RGB")
    enlarged = provider.upscale(image=pixels, long_edge=settings.UPSCALE_LONG_EDGE)
    return replace_product_image(image=image, photo=enlarged, upscaler=provider.name)


def ask(*, request: Request) -> TextAnswer:
    """Send a request about a product to the configured text provider.

    Returns:
        The provider's answer, not validated.

    Raises:
        TextRefusalError: when the provider declines to answer.
        TextProviderError: when the provider fails or cannot be reached.
    """
    return get_text_provider().answer(
        instructions=request.instructions,
        prompt=request.prompt,
        images=[request.photo],
        schema=request.schema,
    )


def read_product_copy(*, request: CopyRequest, answer: TextAnswer) -> WrittenCopy:
    """Validate a provider's answer and convert it to product copy.

    Slugs match case-insensitively. Categories and list values that were not offered
    are dropped.

    Args:
        request: Request the answer belongs to.
        answer: Unvalidated provider answer.

    Raises:
        UnusableCopyError: when the name, a description or the alt text is
            missing or too long, or a free-text value is too long.
    """
    data = answer.data
    answers = data.get("attributes")
    answers = answers if isinstance(answers, dict) else {}
    facts = {}
    for slug, attribute in request.facts.items():
        text = _text(answers.get(slug))
        if len(text) > TEXT_LIMIT:
            raise UnusableCopyError(field=attribute.name, reason="it is too long")
        if slugify(text) not in ("", NONE):
            facts[attribute] = text
    copy = ProductCopy(
        name=_required(data, "name", limit=NAME_LIMIT),
        description=_required(data, "description", limit=TEXT_LIMIT),
        long_description=_required(
            data, "long_description", limit=LONG_TEXT_LIMIT, paragraphs=True
        ),
        alt=_required(data, "alt", limit=TEXT_LIMIT),
        category=request.categories.get(str(data.get("category")).casefold()),
        values=_picked_values(choices=request.choices, answers=answers),
        facts=facts,
    )
    return WrittenCopy(
        copy=copy,
        missing=_text(data.get("missing")),
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
    )


def read_product_filing(*, request: FilingRequest, answer: TextAnswer) -> ProductFiling:
    """Convert a provider's answer to the category and values it chose.

    Slugs match case-insensitively. A category or value that was not offered is
    dropped.

    Args:
        request: Request the answer belongs to.
        answer: Unvalidated provider answer.
    """
    data = answer.data
    answers = data.get("attributes")
    return ProductFiling(
        category=request.categories.get(str(data.get("category")).casefold()),
        values=_picked_values(
            choices=request.choices,
            answers=answers if isinstance(answers, dict) else {},
        ),
        missing=_text(data.get("missing")),
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
    )


def read_product_tags(*, request: TagRequest, answer: TextAnswer) -> ProductTags:
    """Convert a provider's answer to the tags it gave.

    Names are lower-cased. Per kind, the first TAGS_PER_KIND distinct names of at
    most TAG_WORDS words are kept; anything else is dropped.

    Args:
        request: Request the answer belongs to.
        answer: Unvalidated provider answer.
    """
    tags = []
    for kind in MODEL_KINDS:
        names = answer.data.get(kind.value)
        slugs: list[str] = []
        for name in names if isinstance(names, list) else []:
            text = _text(name).casefold()
            slug = slugify(text)
            if not slug or slug in slugs or len(text.split()) > TAG_WORDS:
                continue
            if len(slugs) < TAGS_PER_KIND:
                slugs.append(slug)
                tags.append((kind.value, text))
    return ProductTags(
        tags=tags,
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
    )


def _picked_values(
    *, choices: dict[str, dict[str, AttributeValue]], answers: dict[str, Any]
) -> list[AttributeValue]:
    """Return the offered values an answer names, per attribute, without repeats."""
    values: list[AttributeValue] = []
    for slug, offered in choices.items():
        picked = answers.get(slug)
        for pick in picked if isinstance(picked, list) else [picked]:
            value = offered.get(str(pick).casefold())
            if value is not None and value not in values:
                values.append(value)
    return values


def _text(value: Any, *, paragraphs: bool = False) -> str:
    """Return value with whitespace collapsed, or "" when it is not a string.

    With paragraphs, non-empty lines are kept and separated by a blank line.
    """
    if not isinstance(value, str):
        return ""
    if not paragraphs:
        return " ".join(value.split())
    lines = (" ".join(line.split()) for line in value.splitlines())
    return "\n\n".join(line for line in lines if line)


def _required(
    data: dict[str, Any], field: str, *, limit: int, paragraphs: bool = False
) -> str:
    """Return a field's text; raise UnusableCopyError if it is empty or over limit."""
    text = _text(data.get(field), paragraphs=paragraphs)
    if not text:
        raise UnusableCopyError(field=field, reason="it is empty")
    if len(text) > limit:
        raise UnusableCopyError(field=field, reason="it is too long")
    return text
