import base64
import json
from collections.abc import Sequence
from typing import Any

import anthropic
from anthropic.types import ImageBlockParam, TextBlockParam
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from ai.providers.base import TextAnswer, TextProviderError, TextRefusalError

MAX_TOKENS = 16000
TIMEOUT_SECONDS = 600


class AnthropicProvider:
    """Asks the Claude model named in settings.TEXT_MODEL through Anthropic's API.

    It thinks as hard as settings.TEXT_EFFORT says. The instructions are sent as a
    cached system block, so repeated calls of a run are billed a fraction of them. The
    client retries rate limits and server errors twice by itself.
    """

    def __init__(self) -> None:
        if not settings.ANTHROPIC_API_KEY:
            raise ImproperlyConfigured("AnthropicProvider needs ANTHROPIC_API_KEY.")
        self.name = settings.TEXT_MODEL
        self.client = anthropic.Anthropic(
            api_key=settings.ANTHROPIC_API_KEY, timeout=TIMEOUT_SECONDS
        )

    def answer(
        self,
        *,
        instructions: str,
        prompt: str,
        images: Sequence[bytes],
        schema: dict[str, Any],
    ) -> TextAnswer:
        """Send one message with the photos and read the JSON the model returns.

        Raises:
            TextRefusalError: when the model declines; the message is the reason.
            TextProviderError: when the API fails, the answer is cut off, does not fit
                the schema or is not a JSON object.
        """
        content: list[ImageBlockParam | TextBlockParam] = [
            *(image_block(image) for image in images),
            {"type": "text", "text": prompt},
        ]
        try:
            message = self.client.messages.create(
                model=self.name,
                max_tokens=MAX_TOKENS,
                system=[
                    {
                        "type": "text",
                        "text": instructions,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": content}],
                output_config={
                    "effort": settings.TEXT_EFFORT,
                    "format": {"type": "json_schema", "schema": schema},
                },
            )
        except anthropic.APIStatusError as exc:
            raise TextProviderError(exc.message) from exc
        except anthropic.APIConnectionError as exc:
            raise TextProviderError(f"{type(exc).__name__}: {exc}") from exc
        if message.stop_reason == "refusal":
            details = message.stop_details
            raise TextRefusalError((details and details.category) or "refused")
        if message.stop_reason == "max_tokens":
            raise TextProviderError("The answer was cut off.")
        if message.stop_reason == "schema_enforcement_failed":
            raise TextProviderError("The answer does not fit the schema.")
        text = next(
            (block.text for block in message.content if block.type == "text"), ""
        )
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TextProviderError("The answer is not JSON.") from exc
        if not isinstance(data, dict):
            raise TextProviderError("The answer is not a JSON object.")
        usage = message.usage
        return TextAnswer(
            data=data,
            input_tokens=usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0),
            output_tokens=usage.output_tokens,
        )


def image_block(image: bytes) -> ImageBlockParam:
    """Return a JPEG as a base64 image block of a message."""
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(image).decode(),
        },
    }
