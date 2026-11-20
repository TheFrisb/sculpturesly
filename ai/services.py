from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.utils.text import slugify
from PIL import Image

from ai.exceptions import UnusableCopyError
from ai.providers import get_text_provider, get_upscale_provider
from ai.providers.base import TextAnswer
from ai.selectors import NONE, CopyRequest, get_copy_request
from catalog.models import AttributeValue, Product, ProductImage
from catalog.services import ProductCopy, replace_product_copy, replace_product_image

NAME_LIMIT = 120
TEXT_LIMIT = 255
LONG_TEXT_LIMIT = 1500


@dataclass(frozen=True, slots=True)
class WrittenCopy:
    """Copy a provider wrote for a product, what it found missing and its cost.

    missing names the categories and list values the piece needed and was not
    offered, as the provider put it; empty when it had what it needed.
    """

    copy: ProductCopy
    missing: str
    input_tokens: int
    output_tokens: int


def upscale_product_image(*, image: ProductImage, force: bool = False) -> ProductImage:
    """Enlarge a product photo with the configured provider and store the result.

    The photo is enlarged from its original, so repeating it never stacks one
    enlargement on another. An image this provider already enlarged, or one whose
    longer side is settings.UPSCALE_LONG_EDGE or more, is left alone.

    Args:
        image: Product photo to enlarge.
        force: Enlarge again an image this provider already enlarged.

    Returns:
        The image, on its enlarged file when one was made.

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


def describe_product(*, product: Product, force: bool = False) -> Product:
    """Have the configured text provider write a product's copy and store it.

    The provider is asked outside any transaction. What is stored follows
    replace_product_copy: empty fields are filled, and the name changes only on a
    product that was never published.

    Args:
        product: Product to describe from its photo.
        force: Replace fields that already have a value.

    Returns:
        The product as saved.

    Raises:
        ProductHasNoPhotoError: when the product has no photo.
        TextRefusalError: when the provider declines to answer.
        TextProviderError: when the provider fails.
        UnusableCopyError: when the answer cannot be stored as it is.
        OSError: when the stored file is missing or is not an image.
    """
    request = get_copy_request(product=product)
    written = read_product_copy(request=request, answer=ask_for_copy(request=request))
    return replace_product_copy(
        product=product,
        image=request.image,
        copy=written.copy,
        writer=get_text_provider().name,
        force=force,
    )


def ask_for_copy(*, request: CopyRequest) -> TextAnswer:
    """Send a copy request to the configured text provider.

    Args:
        request: Request built by get_copy_request.

    Returns:
        The provider's answer, not yet checked.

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
    """Check a provider's answer and turn it into copy for the request's product.

    Slugs are matched without regard to case. A category or list value that was
    not offered is dropped; a text that is empty or too long fails the whole answer.

    Args:
        request: Request the answer belongs to.
        answer: What the provider returned.

    Returns:
        The copy with the rows its slugs stand for, and the tokens it cost.

    Raises:
        UnusableCopyError: when the name, a description or the alt text is
            missing or too long, or a free-text value is too long.
    """
    data = answer.data
    answers = data.get("attributes")
    answers = answers if isinstance(answers, dict) else {}
    values: list[AttributeValue] = []
    for slug, choices in request.choices.items():
        picked = answers.get(slug)
        for pick in picked if isinstance(picked, list) else [picked]:
            value = choices.get(str(pick).casefold())
            if value is not None and value not in values:
                values.append(value)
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
        values=values,
        facts=facts,
    )
    return WrittenCopy(
        copy=copy,
        missing=_text(data.get("missing")),
        input_tokens=answer.input_tokens,
        output_tokens=answer.output_tokens,
    )


def _text(value: Any, *, paragraphs: bool = False) -> str:
    """Return value as tidy text, or "" when it is not a string.

    The text is one line, or with paragraphs its non-empty lines as paragraphs
    with an empty line between them.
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
    """Return the text of a field that must be there and fit limit characters."""
    text = _text(data.get(field), paragraphs=paragraphs)
    if not text:
        raise UnusableCopyError(field=field, reason="it is empty")
    if len(text) > limit:
        raise UnusableCopyError(field=field, reason="it is too long")
    return text
