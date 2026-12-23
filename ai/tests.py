import json
import os
import subprocess
from collections.abc import Sequence
from io import StringIO
from itertools import pairwise
from typing import Any, ClassVar
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils.text import slugify
from PIL import Image

from ai.providers import get_text_provider, get_upscale_provider
from ai.providers.base import TextAnswer, TextProviderError, TextRefusalError
from ai.providers.claude_code import TIMEOUT_SECONDS, ClaudeCodeProvider
from ai.selectors import get_filing_request
from ai.services import read_product_filing
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductType,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.testing import make_product
from common.testing import page_settings, png
from tagging.models import ProductTag
from tagging.services import tag_products

COMMANDS = "ai.management.commands"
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


@page_settings
@override_settings(UPSCALE_PROVIDER="ai.tests.FakeUpscaler")
class UpscaleCommandTests(TestCase):
    def test_a_photo_deleted_while_it_is_enlarged_is_skipped(self) -> None:
        get_upscale_provider.cache_clear()
        self.addCleanup(get_upscale_provider.cache_clear)
        product = make_product("Heron")
        ProductImage.objects.create(
            product=product, image=ContentFile(png(), name="p.png")
        )
        out = StringIO()
        call_command("upscale_product_images", stdout=out)
        self.assertIn("skipped (deleted meanwhile)", out.getvalue())
        self.assertIn("upscaled=0 skipped=1 failed=0", out.getvalue())


class FakeUpscaler:
    """Upscale provider during whose work the photos are deleted."""

    name = "fake-upscaler"

    def upscale(self, *, image: Image.Image, long_edge: int) -> Image.Image:
        ProductImage.objects.all().delete()
        return image


class FakeProvider:
    """Text provider that answers from a table by SKU and records what it was asked."""

    name = "fake-model"
    answers: ClassVar[dict[str, dict[str, Any] | Exception]] = {}
    asked: ClassVar[list[dict[str, Any]]] = []

    def answer(
        self,
        *,
        instructions: str,
        prompt: str,
        images: Sequence[bytes],
        schema: dict[str, Any],
    ) -> TextAnswer:
        self.asked.append(
            {"instructions": instructions, "prompt": prompt, "schema": schema}
        )
        sku = prompt.split("SKU: ")[1].splitlines()[0]
        answer = self.answers[sku]
        if isinstance(answer, Exception):
            raise answer
        return TextAnswer(data=answer, input_tokens=100, output_tokens=10)


@page_settings
@override_settings(TEXT_PROVIDER="ai.tests.FakeProvider")
class ProductCommandTests(TestCase):
    def setUp(self) -> None:
        get_text_provider.cache_clear()
        self.addCleanup(get_text_provider.cache_clear)
        FakeProvider.answers = {}
        FakeProvider.asked = []
        self.product_type = ProductType.objects.create(name="Sculpture", slug="s")
        bronze = Category.objects.create(name="Bronze", slug="bronze")
        self.animals = Category.objects.create(
            name="Animals", slug="bronze-animals", parent=bronze
        )
        self.birds = Category.objects.create(
            name="Birds", slug="bronze-birds", parent=bronze
        )
        self.values = {}
        for order, (name, is_filterable, names) in enumerate(
            (
                ("Material", True, ("Bronze", "Marble")),
                ("Subject", True, ("Birds", "Horses")),
                ("Finish", False, ("Brown patina",)),
            )
        ):
            attribute = Attribute.objects.create(
                name=name,
                slug=name.lower(),
                input_type=Attribute.InputType.MULTISELECT,
                is_filterable=is_filterable,
                sortable_order=order,
            )
            ProductTypeAttribute.objects.create(
                product_type=self.product_type, attribute=attribute
            )
            for value in names:
                self.values[value] = AttributeValue.objects.create(
                    attribute=attribute,
                    name=value,
                    slug=slugify(value),
                )

    def piece(self, sku: str, *values: str, **fields: Any) -> Product:
        product = Product.objects.create(
            name=f"Bronze {sku}",
            slug=f"bronze-{sku.lower()}",
            product_type=self.product_type,
            **fields,
        )
        ProductVariant.objects.create(
            product=product, sku=sku, price=10, weight_grams=100, is_default=True
        )
        ProductImage.objects.create(
            product=product, image=ContentFile(png(), name="p.png")
        )
        for value in values:
            ProductAttributeValue.objects.create(
                product=product, value=self.values[value]
            )
        return product

    def run_command(self, name: str, *arguments: str) -> str:
        out = StringIO()
        try:
            call_command(name, *arguments, stdout=out)
        except CommandError as error:
            out.write(f"ERROR {error}")
        return out.getvalue()

    def test_describe_writes_a_product_and_reports_what_was_missing(self) -> None:
        heron = self.piece("H-1")
        FakeProvider.answers["H-1"] = {
            "category": "bronze-birds",
            "attributes": {
                "material": ["bronze"],
                "subject": ["birds"],
                "finish": "Green patina",
            },
            "name": "Heron Mid-Stride",
            "description": "A heron mid-stride, in bronze.",
            "long_description": "A heron.\n\nGreen.",
            "alt": "Bronze heron",
            "missing": "subject: fish; category: ponds",
        }
        output = self.run_command("describe_products")
        asked = FakeProvider.asked[-1]["instructions"]
        self.assertIn("- bronze-birds: Bronze > Birds", asked)
        self.assertIn("- material (Material", asked)
        heron.refresh_from_db()
        self.assertEqual(
            (heron.name, heron.category, heron.writer),
            ("Heron Mid-Stride", self.birds, "fake-model"),
        )
        self.assertEqual(
            {value.name for value in heron.attribute_values.all()},
            {"Bronze", "Birds", "Green patina"},
        )
        self.assertIn('[1/1] H-1: written "Heron Mid-Stride" (100 in, 10 out)', output)
        self.assertIn("written=1 skipped=0 refused=0 failed=0", output)
        self.assertIn("tokens in=100 out=10", output)
        self.assertIn("1  subject: fish", output)
        self.assertIn("No category fitted: 0", output)

    def test_a_forced_run_carries_on_after_the_products_it_skips(self) -> None:
        done, left = self.piece("A-1", writer="m"), self.piece("B-1", writer="m")
        FakeProvider.answers["B-1"] = {
            "category": "bronze-birds",
            "attributes": {},
            "name": "Heron",
            "description": "A heron in bronze.",
            "long_description": "A heron.",
            "alt": "Bronze heron",
            "missing": "",
        }
        output = self.run_command("describe_products", "--force", "--skip", "1")
        self.assertIn("[2/2] B-1: written", output)
        self.assertNotIn("A-1", output)
        done.refresh_from_db()
        left.refresh_from_db()
        self.assertEqual(
            (done.description, left.description), ("", "A heron in bronze.")
        )
        self.assertIn("--skip takes", self.run_command("tag_products", "--skip", "-1"))

    def test_describe_leaves_a_refused_or_failed_product_unwritten(self) -> None:
        refused, failed = self.piece("R-1"), self.piece("F-1")
        FakeProvider.answers = {
            "R-1": TextRefusalError("policy"),
            "F-1": TextProviderError("Usage limit reached"),
        }
        output = self.run_command("describe_products", "--workers", "1")
        self.assertIn("R-1: refused (policy)", output)
        self.assertIn("F-1: failed (Usage limit reached)", output)
        self.assertIn("ERROR Some products failed", output)
        for product in (refused, failed):
            product.refresh_from_db()
            self.assertEqual(product.writer, "")

    def test_refile_asks_only_for_the_named_parts_and_hides_them_on_file(self) -> None:
        self.piece("H-1", "Marble", writer="m", category=self.animals)
        FakeProvider.answers["H-1"] = {"category": "bronze-birds", "missing": ""}
        self.run_command("refile_products", "category")
        asked = FakeProvider.asked[0]
        self.assertEqual(list(asked["schema"]["properties"]), ["category", "missing"])
        self.assertIn("Material on file: Marble", asked["prompt"])
        self.assertNotIn("Category on file", asked["prompt"])
        self.assertIn("bronze-birds: Bronze > Birds", asked["instructions"])
        self.assertNotIn("material (Material", asked["instructions"])

    def question(self, *parts: str) -> list[str]:
        product = self.piece("Q-1", writer="m")
        request = get_filing_request(product=product, parts=parts)
        return request.instructions.splitlines()

    def test_the_question_puts_a_theme_s_rule_once_before_its_categories(self) -> None:
        theme = self.birds.parent
        theme.rule = (
            "Decide in this order.\r\na) A mask? Faces.\r\nb) Feathers? Birds.\n"
        )
        theme.save()
        self.birds.rule = "Any bird,\nalso only its head."
        self.birds.description = "For the page."
        self.birds.save()
        self.animals.description = "Dogs and horses."
        self.animals.save()
        garden = Category.objects.create(name="Garden", slug="garden", rule="Outside.")
        Category.objects.create(name="Off", slug="off", parent=garden, is_active=False)
        lines = self.question("category")
        start = lines.index("Categories, as slug: name")
        self.assertEqual(
            lines[start + 1 : start + 8],
            [
                "Bronze",
                "  Decide in this order.",
                "  a) A mask? Faces.",
                "  b) Feathers? Birds.",
                "- bronze-animals: Bronze > Animals (Dogs and horses.)",
                "- bronze-birds: Bronze > Birds. Any bird, also only its head.",
                "- garden: Garden. Outside.",
            ],
        )

    def test_the_question_gives_a_list_by_group_and_a_line_to_a_value_with_a_rule(
        self,
    ) -> None:
        subject = Attribute.objects.get(slug="subject")
        subject.rule = "What the piece\nshows."
        subject.save()
        for order, (name, group, rule) in enumerate(
            (
                ("Birds", "Animals", "Any bird."),
                ("Horses", "Animals", ""),
                ("Women", "People", ""),
                ("Men", "People", ""),
            )
        ):
            AttributeValue.objects.update_or_create(
                attribute=subject,
                slug=name.lower(),
                defaults={
                    "name": name,
                    "group": group,
                    "rule": rule,
                    "sortable_order": order,
                },
            )
        lines = self.question("material", "subject")
        start = lines.index("Attributes")
        self.assertEqual(
            lines[start + 1 : start + 7],
            [
                (
                    "- material (Material; any that apply): "
                    "bronze = Bronze; marble = Marble"
                ),
                "- subject (Subject; any that apply): What the piece shows.",
                "  Animals",
                "  - birds = Birds: Any bird.",
                "  - horses = Horses",
                "  People: women = Women; men = Men",
            ],
        )

    def test_refile_replaces_the_parts_and_keeps_the_rest(self) -> None:
        heron = self.piece(
            "H-1", "Marble", "Horses", "Brown patina", writer="m", category=self.animals
        )
        FakeProvider.answers["H-1"] = {
            "category": "bronze-birds",
            "attributes": {"subject": ["birds"]},
            "missing": "",
        }
        output = self.run_command("refile_products", "category", "subject")
        heron.refresh_from_db()
        self.assertEqual(heron.category, self.birds)
        self.assertEqual(
            {value.name for value in heron.attribute_values.all()},
            {"Marble", "Birds", "Brown patina"},
        )
        self.assertEqual(heron.name, "Bronze H-1")
        self.assertIn(
            "H-1: filed bronze-animals → bronze-birds; subject: Horses → Birds", output
        )

    def test_refile_dry_run_and_an_answer_of_none_change_nothing(self) -> None:
        heron = self.piece("H-1", "Horses", writer="m", category=self.animals)
        FakeProvider.answers["H-1"] = {
            "category": "none",
            "attributes": {"subject": ["birds"]},
            "missing": "category: herons",
        }
        output = self.run_command("refile_products", "category", "subject", "--dry-run")
        self.assertIn("H-1: drafted subject: Horses → Birds", output)
        self.assertIn("No category fitted: 1", output)
        heron.refresh_from_db()
        self.assertEqual(heron.category, self.animals)
        self.assertEqual([v.name for v in heron.attribute_values.all()], ["Horses"])

    def test_refile_takes_published_or_written_products_from_skip_on(self) -> None:
        self.piece("A-1")
        self.piece("B-1", is_published=True)
        self.piece("C-1", writer="m")
        FakeProvider.answers["C-1"] = {"attributes": {"subject": []}, "missing": ""}
        output = self.run_command("refile_products", "subject", "--skip", "1")
        self.assertIn("[2/2] C-1: same", output)
        self.assertIn("Left as they were: 1", output)

    def test_refile_skips_a_product_deleted_while_the_model_answers(self) -> None:
        heron = self.piece("H-1", "Horses", writer="m")
        FakeProvider.answers["H-1"] = {
            "attributes": {"subject": ["birds"]},
            "missing": "",
        }

        def delete(*, request: Any, answer: TextAnswer) -> Any:
            Product.objects.filter(pk=heron.pk).delete()
            return read_product_filing(request=request, answer=answer)

        with mock.patch(f"{COMMANDS}.refile_products.read_product_filing", delete):
            output = self.run_command("refile_products", "subject")
        self.assertIn("H-1: skipped (deleted meanwhile)", output)
        self.assertIn("filed=0 skipped=1 refused=0 failed=0", output)

    def test_refile_keeps_a_category_changed_while_the_model_answers(self) -> None:
        heron = self.piece("H-1", "Horses", writer="m", category=self.animals)
        FakeProvider.answers["H-1"] = {
            "attributes": {"subject": ["birds"]},
            "missing": "",
        }

        def move(*, request: Any, answer: TextAnswer) -> Any:
            Product.objects.filter(pk=heron.pk).update(category=self.birds)
            return read_product_filing(request=request, answer=answer)

        with mock.patch(f"{COMMANDS}.refile_products.read_product_filing", move):
            self.run_command("refile_products", "subject")
        heron.refresh_from_db()
        self.assertEqual(heron.category, self.birds)
        self.assertEqual([v.name for v in heron.attribute_values.all()], ["Birds"])

    def test_refile_refuses_a_part_that_is_not_a_filter(self) -> None:
        output = self.run_command("refile_products", "finish")
        self.assertIn("not finish", output)

    def test_tag_gives_the_models_tags_and_shows_them_to_the_next_product(
        self,
    ) -> None:
        heron, horse = self.piece("H-1", writer="m"), self.piece("H-2", writer="m")
        tag_products(products=Product.objects.all(), kind="note", name="window")
        FakeProvider.answers["H-1"] = {
            "material": ["Bronze"],
            "subject": ["Heron", "bird", "heron", "a very long tag of many words"],
            "object": ["sculpture"],
            "style": [],
            "theme": "water",
            "colour": ["green patina", "c2", "c3", "c4", "c5", "c6"],
            "use": ["garden", " "],
        }
        FakeProvider.answers["H-2"] = {"subject": ["horse"]}
        output = self.run_command("tag_products", "--workers", "1")
        self.assertEqual(
            sorted(
                ProductTag.objects.filter(
                    product=heron, source=ProductTag.Source.MODEL
                ).values_list("tag__kind", "tag__name")
            ),
            [
                ("colour", "c2"),
                ("colour", "c3"),
                ("colour", "c4"),
                ("colour", "c5"),
                ("colour", "green patina"),
                ("material", "bronze"),
                ("object", "sculpture"),
                ("subject", "bird"),
                ("subject", "heron"),
                ("use", "garden"),
            ],
        )
        self.assertEqual(heron.tags.filter(kind="note").count(), 1)
        self.assertEqual(horse.tags.filter(kind="subject").count(), 1)
        first, second = FakeProvider.asked
        self.assertNotIn("Tags in use", first["prompt"])
        self.assertIn("- subject: bird; heron", second["prompt"])
        self.assertNotIn("window", second["prompt"])
        self.assertEqual(first["instructions"], second["instructions"])
        self.assertIn("H-1: tagged 10 tags", output)
        self.assertIn("tagged=2 skipped=0", output)
        self.assertIn("Tags given: 11", output)

    def test_tag_leaves_tagged_products_alone_unless_forced(self) -> None:
        heron = self.piece("H-1", is_published=True)
        self.piece("U-1")
        FakeProvider.answers["H-1"] = {"subject": ["heron"]}
        self.run_command("tag_products")
        FakeProvider.answers["H-1"] = {"subject": ["bird"]}
        self.assertIn("tagged=0", self.run_command("tag_products"))
        output = self.run_command("tag_products", "--force", "--dry-run")
        self.assertIn("H-1: drafted", output)
        self.assertIn("    subject: bird", output)
        self.assertEqual([tag.name for tag in heron.tags.all()], ["heron"])
        self.run_command("tag_products", "--force")
        self.assertEqual([tag.name for tag in heron.tags.all()], ["bird"])
