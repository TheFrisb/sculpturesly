import base64
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from ai.providers.base import TextAnswer, TextProviderError, TextRefusalError

COMMAND = "claude"
EFFORT = "low"
TIMEOUT_SECONDS = 180
ERROR_LIMIT = 300
OTHER_LOGINS = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
    }
)


class ClaudeCodeProvider:
    """Asks the Claude model named in settings.TEXT_MODEL through the Claude Code CLI.

    Every call runs `claude -p` once as a plain model call: the instructions are the
    whole system prompt, and no tools, settings, plugins or MCP servers are loaded.
    It uses the login of the machine it runs on, never an API key from the
    environment. Calls with the same instructions share the CLI's prompt cache.
    """

    def __init__(self) -> None:
        command = shutil.which(COMMAND)
        if command is None:
            raise ImproperlyConfigured(
                f"ClaudeCodeProvider needs the {COMMAND} command on the PATH."
            )
        self.name = settings.TEXT_MODEL
        self.command = command

    def answer(
        self,
        *,
        instructions: str,
        prompt: str,
        images: Sequence[bytes],
        schema: dict[str, Any],
    ) -> TextAnswer:
        """Run the CLI on one message with the photos and read its structured answer.

        Raises:
            TextRefusalError: when the model declines.
            TextProviderError: when the CLI cannot be run, takes longer than
                TIMEOUT_SECONDS, reports an error such as a spent usage limit, or
                gives no answer that fits the schema.
        """
        message = {
            "type": "user",
            "parent_tool_use_id": None,
            "message": {
                "role": "user",
                "content": [
                    *(_image_block(image) for image in images),
                    {"type": "text", "text": prompt},
                ],
            },
        }
        try:
            run = subprocess.run(
                self._arguments(instructions=instructions, schema=schema),
                input=json.dumps(message) + "\n",
                capture_output=True,
                encoding="utf-8",
                timeout=TIMEOUT_SECONDS,
                cwd=tempfile.gettempdir(),
                env=_environment(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TextProviderError(
                f"No answer within {TIMEOUT_SECONDS} seconds."
            ) from exc
        except OSError as exc:
            raise TextProviderError(f"{type(exc).__name__}: {exc}") from exc
        result = _result(run.stdout)
        if result is None:
            raise TextProviderError(
                _brief(run.stderr) or f"{COMMAND} ended with code {run.returncode}."
            )
        if result.get("stop_reason") == "refusal":
            raise TextRefusalError(_brief(result.get("result")) or "refused")
        if result.get("is_error") or result.get("subtype") != "success":
            raise TextProviderError(
                _brief(result.get("result")) or str(result.get("subtype"))
            )
        data = result.get("structured_output")
        if not isinstance(data, dict):
            raise TextProviderError("The answer is not a JSON object.")
        usage = result.get("usage") or {}
        return TextAnswer(
            data=data,
            input_tokens=(usage.get("input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0),
            output_tokens=usage.get("output_tokens") or 0,
        )

    def _arguments(self, *, instructions: str, schema: dict[str, Any]) -> list[str]:
        """Return the command line of one call, the same for every call of a run."""
        return [
            self.command,
            "--print",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            self.name,
            "--effort",
            EFFORT,
            "--system-prompt",
            instructions,
            "--json-schema",
            json.dumps(schema),
            "--tools",
            "",
            "--safe-mode",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--permission-prompts",
            "none",
        ]


def _environment() -> dict[str, str]:
    """Return the environment without the variables that replace the CLI's login."""
    return {key: value for key, value in os.environ.items() if key not in OTHER_LOGINS}


def _image_block(image: bytes) -> dict[str, Any]:
    """Return a JPEG as a base64 image block of a message."""
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(image).decode(),
        },
    }


def _result(output: str) -> dict[str, Any] | None:
    """Return the last result event among the CLI's JSON lines, or None."""
    for line in reversed(output.splitlines()):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            return event
    return None


def _brief(text: Any) -> str:
    """Return text on one line, cut to ERROR_LIMIT; "" when it is not a string."""
    if not isinstance(text, str):
        return ""
    return " ".join(text.split())[:ERROR_LIMIT]
