from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from PIL import Image


class UpscaleProviderError(Exception):
    """A provider could not enlarge a photo."""


class UpscaleProvider(Protocol):
    """Upscale provider contract; get_upscale_provider builds it with no arguments."""

    name: str

    def upscale(self, *, image: Image.Image, long_edge: int) -> Image.Image:
        """Enlarge a photo so its longer side is long_edge pixels.

        Args:
            image: Photo in RGB.
            long_edge: Longer side of the result, in pixels.

        Returns:
            A new RGB photo with the proportions of image.

        Raises:
            UpscaleProviderError: when the provider fails or cannot be reached.
        """
        ...


class TextProviderError(Exception):
    """A provider failed, could not be reached or gave an answer that cannot be read."""


class TextRefusalError(TextProviderError):
    """A provider declined to answer."""


@dataclass(frozen=True, slots=True)
class TextAnswer:
    """A provider's answer: data that fits the schema, and the tokens billed for it."""

    data: dict[str, Any]
    input_tokens: int
    output_tokens: int


class TextProvider(Protocol):
    """Text provider contract; get_text_provider builds it with no arguments.

    One instance is called from several threads at once.
    """

    name: str

    def answer(
        self,
        *,
        instructions: str,
        prompt: str,
        images: Sequence[bytes],
        schema: dict[str, Any],
    ) -> TextAnswer:
        """Answer a prompt about some photos with data that fits a JSON Schema.

        Args:
            instructions: Standing rules, the same for every product of a product type
                and so worth caching.
            prompt: What is asked this time.
            images: JPEG files the prompt is about.
            schema: JSON Schema of the answer, made of objects whose properties are
                all required, strings, string enums and arrays of those.

        Returns:
            The answer as data that fits schema, with the tokens it took.

        Raises:
            TextRefusalError: when the provider declines to answer.
            TextProviderError: when the provider fails or cannot be reached.
        """
        ...
