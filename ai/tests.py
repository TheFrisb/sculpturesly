import json
import os
import subprocess
from itertools import pairwise
from typing import Any
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from ai.providers.base import TextProviderError, TextRefusalError
from ai.providers.claude_code import TIMEOUT_SECONDS, ClaudeCodeProvider

SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
    "additionalProperties": False,
}
USAGE = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 30,
    "cache_read_input_tokens": 500,
    "output_tokens": 40,
}


def result_line(**fields: Any) -> str:
    event = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "stop_reason": "tool_use",
        "result": "",
        "structured_output": {"name": "Heron"},
        "usage": USAGE,
    }
    return json.dumps({**event, **fields})


@override_settings(TEXT_MODEL="claude-test")
class ClaudeCodeProviderTests(SimpleTestCase):
    def ask(
        self, output: str = "", *, error: str = "", code: int = 0
    ) -> tuple[Any, mock.Mock]:
        run = mock.Mock(
            return_value=subprocess.CompletedProcess(
                args=[], returncode=code, stdout=output, stderr=error
            )
        )
        with (
            mock.patch("ai.providers.claude_code.shutil.which", return_value="/c"),
            mock.patch("ai.providers.claude_code.subprocess.run", run),
        ):
            answer = ClaudeCodeProvider().answer(
                instructions="Rules",
                prompt="Name on file: Heron",
                images=[b"jpeg"],
                schema=SCHEMA,
            )
        return answer, run

    def test_the_answer_is_the_structured_output_with_every_token_counted(self) -> None:
        lines = [
            json.dumps({"type": "system", "subtype": "init"}),
            "not json",
            result_line(),
        ]
        answer, _ = self.ask("\n".join(lines))
        self.assertEqual(answer.data, {"name": "Heron"})
        self.assertEqual(answer.input_tokens, 532)
        self.assertEqual(answer.output_tokens, 40)

    def test_the_message_carries_the_photo_before_the_prompt(self) -> None:
        _, run = self.ask(result_line())
        content = json.loads(run.call_args.kwargs["input"])["message"]["content"]
        self.assertEqual([block["type"] for block in content], ["image", "text"])
        self.assertEqual(content[0]["source"]["data"], "anBlZw==")
        self.assertEqual(content[1]["text"], "Name on file: Heron")

    def test_the_command_is_a_plain_call_of_the_configured_model(self) -> None:
        _, run = self.ask(result_line())
        arguments = run.call_args.args[0]
        named = dict(pairwise(arguments))
        self.assertEqual(arguments[0], "/c")
        self.assertEqual(named["--model"], "claude-test")
        self.assertEqual(named["--system-prompt"], "Rules")
        self.assertEqual(json.loads(named["--json-schema"]), SCHEMA)
        self.assertEqual(named["--tools"], "")
        self.assertEqual(run.call_args.kwargs["timeout"], TIMEOUT_SECONDS)

    def test_the_cli_never_gets_an_api_key_from_the_environment(self) -> None:
        keys = {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t", "KEPT": "1"}
        with mock.patch.dict(os.environ, keys):
            _, run = self.ask(result_line())
        environment = run.call_args.kwargs["env"]
        self.assertNotIn("ANTHROPIC_API_KEY", environment)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", environment)
        self.assertEqual(environment["KEPT"], "1")

    def test_a_refusal_is_a_refusal_error(self) -> None:
        line = result_line(stop_reason="refusal", is_error=True, result="Declined")
        with self.assertRaisesMessage(TextRefusalError, "Declined"):
            self.ask(line)

    def test_an_error_result_is_a_provider_error_with_its_text(self) -> None:
        line = result_line(is_error=True, result="Usage limit reached")
        with self.assertRaisesMessage(TextProviderError, "Usage limit reached"):
            self.ask(line)

    def test_a_run_that_did_not_succeed_is_a_provider_error(self) -> None:
        with self.assertRaisesMessage(TextProviderError, "error_max_turns"):
            self.ask(result_line(subtype="error_max_turns", result=None))

    def test_no_result_line_is_a_provider_error_with_what_the_cli_said(self) -> None:
        with self.assertRaisesMessage(TextProviderError, "Not logged in"):
            self.ask("", error="Not logged in\n", code=1)

    def test_an_answer_that_is_not_an_object_is_a_provider_error(self) -> None:
        with self.assertRaises(TextProviderError):
            self.ask(result_line(structured_output=None))

    def test_a_slow_or_missing_cli_is_a_provider_error(self) -> None:
        for error in (
            subprocess.TimeoutExpired(cmd="claude", timeout=TIMEOUT_SECONDS),
            FileNotFoundError("claude"),
        ):
            with (
                self.subTest(error=type(error).__name__),
                mock.patch("ai.providers.claude_code.shutil.which", return_value="/c"),
                mock.patch(
                    "ai.providers.claude_code.subprocess.run", side_effect=error
                ),
                self.assertRaises(TextProviderError),
            ):
                ClaudeCodeProvider().answer(
                    instructions="", prompt="", images=[], schema=SCHEMA
                )

    def test_it_needs_the_command_on_the_path(self) -> None:
        with (
            mock.patch("ai.providers.claude_code.shutil.which", return_value=None),
            self.assertRaises(ImproperlyConfigured),
        ):
            ClaudeCodeProvider()
