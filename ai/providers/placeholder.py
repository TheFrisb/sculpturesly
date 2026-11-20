from collections.abc import Sequence
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from ai.providers.base import TextAnswer


class PlaceholderProvider:
    """Stand-in for development without an API key: stock text that fits the schema.

    It looks at no photo and calls nothing. It refuses to load unless DEBUG is on.
    """

    name = "placeholder"

    def __init__(self) -> None:
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                "PlaceholderProvider writes stock text; it only runs with DEBUG on."
            )

    def answer(
        self,
        *,
        instructions: str,
        prompt: str,
        images: Sequence[bytes],
        schema: dict[str, Any],
    ) -> TextAnswer:
        """Return the simplest data that fits schema, at no cost."""
        return TextAnswer(data=_fill(schema), input_tokens=0, output_tokens=0)


def _fill(schema: dict[str, Any]) -> Any:
    """Return a value for schema: the first enum entry, or stock text."""
    if "enum" in schema:
        return schema["enum"][0]
    if schema["type"] == "object":
        return {key: _fill(part) for key, part in schema["properties"].items()}
    if schema["type"] == "array":
        return [_fill(schema["items"])]
    return "Placeholder"
