from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import IntegrityError
from django.db.models import Exists, OuterRef, Q, QuerySet

from ai.exceptions import ProductHasNoPhotoError
from ai.providers import get_text_provider
from ai.providers.base import TextAnswer, TextProviderError, TextRefusalError
from ai.selectors import CopyRequest, get_copy_request
from ai.services import WrittenCopy, ask_for_copy, read_product_copy
from catalog.models import (
    Attribute,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductVariant,
)
from catalog.services import replace_product_copy

MAX_FAILURES_IN_A_ROW = 5
MISSING_SHOWN = 20


class Command(BaseCommand):
    help = (
        "Have the configured text provider write each product's name, description "
        "and alt text from its photo, and pick its category and attribute values. "
        "Takes unpublished products that were not written yet unless told "
        "otherwise. Nothing is published. Safe to stop and run again."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--sku",
            action="append",
            default=[],
            help="Only the product that has this variant SKU, published or not; "
            "repeatable.",
        )
        parser.add_argument(
            "--published",
            action="store_true",
            help="Only published products: their empty fields are filled and their "
            "names stay.",
        )
        parser.add_argument("--limit", type=int, help="Stop after this many products.")
        again = parser.add_mutually_exclusive_group()
        again.add_argument(
            "--gaps",
            action="append",
            default=[],
            metavar="WHAT",
            help="Instead of unwritten products, written ones that have no "
            "category (WHAT is category) or no value of an attribute (WHAT is its "
            "slug). Only their empty fields are filled; repeatable.",
        )
        again.add_argument(
            "--force",
            action="store_true",
            help="Also products that were written already, replacing fields that "
            "have a value.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Ask the provider and print what it wrote; store nothing.",
        )
        parser.add_argument(
            "--workers",
            type=int,
            default=4,
            help="How many products the provider is asked about at once.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options["workers"] < 1 or (options["limit"] or 1) < 1:
            raise CommandError("--workers and --limit take a number of 1 or more.")
        try:
            provider = get_text_provider()
        except (ImportError, ImproperlyConfigured) as exc:
            raise CommandError(f"Cannot load {settings.TEXT_PROVIDER}: {exc}") from exc
        products = self._products(options=options)
        ids = list(products.values_list("pk", flat=True)[: options["limit"]])
        if options["sku"] and not options["force"] and not options["gaps"]:
            named = self._products(options={**options, "force": True})
            written = named.exclude(writer="").count()
            if written:
                self.stdout.write(
                    f"Left alone because written before: {written}. Add --force "
                    "to write them again."
                )
        counts: Counter[str] = Counter()
        missing: Counter[str] = Counter()
        failures = 0
        stopped = ""
        try:
            with ThreadPoolExecutor(max_workers=options["workers"]) as pool:
                numbered = enumerate(ids, start=1)
                for chunk in batched(numbered, options["workers"], strict=False):
                    requests = [self._request(pk=pk) for _, pk in chunk]
                    answers = pool.map(_ask, requests)
                    rows = zip(chunk, requests, answers, strict=True)
                    for (position, pk), request, answer in rows:
                        outcome, note, written = self._finish(
                            request=request,
                            answer=answer,
                            writer=provider.name,
                            options=options,
                        )
                        label = (
                            request.sku or f"product {pk}"
                            if isinstance(request, CopyRequest)
                            else f"product {pk}"
                        )
                        self.stdout.write(
                            f"[{position}/{len(ids)}] {label}: {outcome} {note}"
                        )
                        counts[outcome] += 1
                        failures = failures + 1 if outcome == "failed" else 0
                        if written is not None:
                            counts["input"] += written.input_tokens
                            counts["output"] += written.output_tokens
                            counts["uncategorised"] += written.copy.category is None
                            missing.update(
                                part.strip().casefold()
                                for part in written.missing.split(";")
                                if part.strip()
                            )
                    if failures >= MAX_FAILURES_IN_A_ROW:
                        stopped = f"Stopped after {failures} failures in a row."
                        break
        except KeyboardInterrupt:
            stopped = "Stopped; run it again to carry on."
        self._report(
            name=provider.name, counts=counts, missing=missing, options=options
        )
        if stopped:
            raise CommandError(stopped)
        if counts["failed"]:
            raise CommandError("Some products failed; see the lines above.")

    def _products(self, *, options: dict[str, Any]) -> QuerySet[Product]:
        """Return the products to describe, oldest first."""
        products = Product.objects.order_by("pk")
        if options["sku"]:
            variants = ProductVariant.objects.filter(sku__in=options["sku"])
            products = products.filter(pk__in=variants.values("product_id"))
        else:
            products = products.filter(
                Exists(ProductImage.objects.filter(product=OuterRef("pk")))
            )
        if options["published"] or not options["sku"]:
            products = products.filter(is_published=options["published"])
        if options["gaps"]:
            return products.exclude(writer="").filter(self._gaps(options["gaps"]))
        if options["force"]:
            return products
        return products.filter(writer="")

    def _gaps(self, names: list[str]) -> Q:
        """Return the condition that a product lacks any of the named things."""
        condition = Q()
        for name in names:
            if name == "category":
                condition |= Q(category=None)
                continue
            attribute = Attribute.objects.filter(slug=name).first()
            if attribute is None:
                raise CommandError(
                    f"--gaps takes category or an attribute's slug, not {name}."
                )
            values = ProductAttributeValue.objects.filter(
                product=OuterRef("pk"), value__attribute=attribute
            )
            condition |= ~Q(Exists(values))
        return condition

    def _request(self, *, pk: int) -> CopyRequest | tuple[str, str]:
        """Build the request for a product read fresh, or say why there is none."""
        product = Product.objects.filter(pk=pk).first()
        if product is None:
            return "skipped", "(deleted meanwhile)"
        try:
            return get_copy_request(product=product)
        except ProductHasNoPhotoError:
            return "skipped", "(no photo)"
        except OSError as exc:
            return "failed", f"({type(exc).__name__}: {exc})"

    def _finish(
        self,
        *,
        request: CopyRequest | tuple[str, str],
        answer: TextAnswer | TextProviderError | None,
        writer: str,
        options: dict[str, Any],
    ) -> tuple[str, str, WrittenCopy | None]:
        """Store or print what was written; return the outcome, a note and the copy."""
        if not isinstance(request, CopyRequest):
            return *request, None
        if isinstance(answer, TextRefusalError):
            return "refused", f"({answer})", None
        if not isinstance(answer, TextAnswer):
            return "failed", f"({answer})", None
        try:
            written = read_product_copy(request=request, answer=answer)
            tokens = f"({written.input_tokens:,} in, {written.output_tokens:,} out)"
            if options["dry_run"]:
                return "drafted", f"{tokens}\n{_draft(written)}", written
            product = replace_product_copy(
                product=request.product,
                image=request.image,
                copy=written.copy,
                writer=writer,
                force=options["force"],
            )
        except Product.DoesNotExist:
            return "skipped", "(deleted meanwhile)", None
        except ValidationError as exc:
            return "failed", f"({' '.join(exc.messages)})", None
        except IntegrityError as exc:
            return "failed", f"({type(exc).__name__}: {exc})".replace("\n", " "), None
        kept = "" if product.name == written.copy.name else ", name kept"
        return "written", f'"{product.name}"{kept} {tokens}', written

    def _report(
        self,
        *,
        name: str,
        counts: Counter[str],
        missing: Counter[str],
        options: dict[str, Any],
    ) -> None:
        """Print the totals, the uncategorised count and what the lists lacked."""
        done = "drafted" if options["dry_run"] else "written"
        self.stdout.write(
            f"{name}: {done}={counts[done]} skipped={counts['skipped']} "
            f"refused={counts['refused']} failed={counts['failed']} "
            f"tokens in={counts['input']:,} out={counts['output']:,}"
        )
        if counts[done]:
            self.stdout.write(f"No category fitted: {counts['uncategorised']}")
        if missing:
            self.stdout.write("Asked for and not on your lists:")
            for text, count in missing.most_common(MISSING_SHOWN):
                self.stdout.write(f"  {count:>5}  {text}")


def _ask(
    request: CopyRequest | tuple[str, str],
) -> TextAnswer | TextProviderError | None:
    """Ask the provider from a worker thread; return its error instead of raising."""
    if not isinstance(request, CopyRequest):
        return None
    try:
        return ask_for_copy(request=request)
    except TextProviderError as exc:
        return exc


def _draft(written: WrittenCopy) -> str:
    """Return written copy as indented lines, one field per line."""
    copy = written.copy
    lines = [
        f"name: {copy.name}",
        f"description: {copy.description}",
        *(f"  {line}" for line in copy.long_description.split("\n\n")),
        f"alt: {copy.alt}",
        f"category: {copy.category.slug if copy.category else '-'}",
        *(f"{value.attribute.name}: {value.name}" for value in copy.values),
        *(f"{attribute.name}: {text}" for attribute, text in copy.facts.items()),
        f"missing: {written.missing or '-'}",
    ]
    return "\n".join(f"    {line}" for line in lines)
