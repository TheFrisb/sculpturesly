from collections import Counter
from collections.abc import Callable, Iterator, Sequence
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
from ai.selectors import Request
from ai.services import ask
from catalog.models import Product, ProductImage, ProductVariant

PUBLISHED_OR_WRITTEN = Q(is_published=True) | ~Q(writer="")
MAX_FAILURES_IN_A_ROW = 5
MISSING_SHOWN = 20

Skip = tuple[str, str]


class ProductBatchCommand[R: Request](BaseCommand):
    """A command that asks the text provider about products, several at once.

    A subclass names the products, builds each one's request and stores its
    answer. Requests go out from worker threads; answers are stored one at a time,
    in the order of the products. A product that fails or is refused is left as it
    was, and MAX_FAILURES_IN_A_ROW failures in a row stop the run.
    """

    done = "written"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--sku",
            action="append",
            default=[],
            help="Only the product that has this variant SKU; repeatable.",
        )
        parser.add_argument("--limit", type=int, help="Stop after this many products.")
        parser.add_argument(
            "--skip",
            type=int,
            default=0,
            help="Leave out this many products from the start, to carry on a run "
            "that stopped: give the number on the last line that succeeded.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Ask the provider and print what it answered; store nothing.",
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
        if options["skip"] < 0:
            raise CommandError("--skip takes a number of 0 or more.")
        try:
            provider = get_text_provider()
        except (ImportError, ImproperlyConfigured) as exc:
            raise CommandError(f"Cannot load {settings.TEXT_PROVIDER}: {exc}") from exc
        ids = self.get_ids(options=options)
        self.counts: Counter[str] = Counter()
        self.missing: Counter[str] = Counter()
        self.not_done: list[str] = []
        failures = 0
        stopped = ""
        try:
            rows = _ask_in_batches(
                ids=ids,
                workers=options["workers"],
                build=lambda pk: self._request(pk=pk, options=options),
                ask=self.ask,
            )
            first = options["skip"] + 1
            for position, (pk, request, answer) in enumerate(rows, start=first):
                outcome, note = self._finish(
                    request=request,
                    answer=answer,
                    writer=provider.name,
                    options=options,
                )
                label = (request.sku if isinstance(request, Request) else "") or (
                    f"product {pk}"
                )
                self.stdout.write(
                    f"[{position}/{options['skip'] + len(ids)}] {label}: "
                    f"{outcome} {note}"
                )
                self.counts[outcome] += 1
                if outcome in ("failed", "refused") and isinstance(request, Request):
                    self.not_done.append(request.sku)
                failures = failures + 1 if outcome == "failed" else 0
                if failures >= MAX_FAILURES_IN_A_ROW:
                    stopped = f"Stopped after {failures} failures in a row."
                    break
        except KeyboardInterrupt:
            stopped = "Stopped; run it again to carry on."
        self.report(name=provider.name, options=options)
        if stopped:
            raise CommandError(stopped)
        if self.counts["failed"]:
            raise CommandError("Some products failed; see the lines above.")

    def get_ids(self, *, options: dict[str, Any]) -> list[int]:
        """Return the ids of the products to ask about, in order.

        Leaves out the first --skip of them and stops after --limit more.
        """
        products = self.get_products(options=options).values_list("pk", flat=True)
        end = options["limit"] and options["skip"] + options["limit"]
        return list(products[options["skip"] : end])

    def get_products(self, *, options: dict[str, Any]) -> QuerySet[Product]:
        """Return the products to ask about, in the order they are handled."""
        raise NotImplementedError

    def get_request(self, *, product: Product, options: dict[str, Any]) -> R:
        """Build the request for a product.

        Raises:
            ProductHasNoPhotoError: when the product has no photo.
            OSError: when the stored file is missing or is not an image.
        """
        raise NotImplementedError

    def ask(self, *, request: R) -> TextAnswer:
        """Ask the provider about a product; called from a worker thread.

        Raises:
            TextProviderError: when the provider declines, fails or cannot be reached.
        """
        return ask(request=request)

    def store(
        self, *, request: R, answer: TextAnswer, writer: str, options: dict
    ) -> Skip:
        """Store a provider's answer, or with --dry-run only describe it.

        Returns:
            The outcome, one word, and a note for the product's line.

        Raises:
            Product.DoesNotExist: when the product was deleted meanwhile.
            ValidationError: when the answer cannot be used or breaks a rule.
            IntegrityError: when the database refuses what was written.
        """
        raise NotImplementedError

    def report(self, *, name: str, options: dict[str, Any]) -> None:
        """Print the totals of the run and what the provider's lists lacked."""
        done = "drafted" if options["dry_run"] else self.done
        counts = self.counts
        self.stdout.write(
            f"{name}: {done}={counts[done]} skipped={counts['skipped']} "
            f"refused={counts['refused']} failed={counts['failed']} "
            f"tokens in={counts['input']:,} out={counts['output']:,}"
        )
        if self.not_done:
            skus = " ".join(f"--sku {sku}" for sku in self.not_done)
            self.stdout.write(f"Not done, to run again: {skus}")
        if self.missing:
            self.stdout.write("Asked for and not on your lists:")
            for text, count in self.missing.most_common(MISSING_SHOWN):
                self.stdout.write(f"  {count:>5}  {text}")

    def chosen(
        self, *, products: QuerySet[Product], options: dict[str, Any]
    ) -> QuerySet[Product]:
        """Return the products named with --sku, or without it those with a photo."""
        if options["sku"]:
            variants = ProductVariant.objects.filter(sku__in=options["sku"])
            return products.filter(pk__in=variants.values("product_id"))
        photos = ProductImage.objects.filter(product=OuterRef("pk"))
        return products.filter(Exists(photos))

    def note_missing(self, *, text: str) -> None:
        """Count what a provider needed and was not offered, part by part."""
        self.missing.update(
            part.strip().casefold() for part in text.split(";") if part.strip()
        )

    def _request(self, *, pk: int, options: dict[str, Any]) -> R | Skip:
        """Build the request for a product read fresh, or say why there is none."""
        product = Product.objects.filter(pk=pk).first()
        if product is None:
            return "skipped", "(deleted meanwhile)"
        try:
            return self.get_request(product=product, options=options)
        except ProductHasNoPhotoError:
            return "skipped", "(no photo)"
        except OSError as exc:
            return "failed", f"({type(exc).__name__}: {exc})"

    def _finish(
        self,
        *,
        request: R | Skip,
        answer: TextAnswer | TextProviderError | None,
        writer: str,
        options: dict[str, Any],
    ) -> Skip:
        """Store one answer; return the outcome and a note for the product's line."""
        if not isinstance(request, Request):
            return request
        if isinstance(answer, TextRefusalError):
            return "refused", f"({answer})"
        if not isinstance(answer, TextAnswer):
            return "failed", f"({answer})"
        self.counts["input"] += answer.input_tokens
        self.counts["output"] += answer.output_tokens
        tokens = f"({answer.input_tokens:,} in, {answer.output_tokens:,} out)"
        try:
            outcome, note = self.store(
                request=request, answer=answer, writer=writer, options=options
            )
        except Product.DoesNotExist:
            return "skipped", "(deleted meanwhile)"
        except ValidationError as exc:
            return "failed", f"({' '.join(exc.messages)})"
        except IntegrityError as exc:
            return "failed", f"({type(exc).__name__}: {exc})".replace("\n", " ")
        first, _, rest = note.partition("\n")
        return outcome, f"{first} {tokens}".strip() + (f"\n{rest}" if rest else "")


def _ask_in_batches[R: Request](
    *,
    ids: Sequence[int],
    workers: int,
    build: Callable[[int], R | Skip],
    ask: Callable[..., TextAnswer],
) -> Iterator[tuple[int, R | Skip, TextAnswer | TextProviderError | None]]:
    """Yield each id with its request and the provider's answer, in order.

    Requests are built in the calling thread, workers at a time, and asked from
    worker threads. A request that could not be built comes with None, and a
    provider error comes in place of the answer.
    """

    def answer(request: R | Skip) -> TextAnswer | TextProviderError | None:
        if not isinstance(request, Request):
            return None
        try:
            return ask(request=request)
        except TextProviderError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for chunk in batched(ids, workers, strict=False):
            requests = [build(pk) for pk in chunk]
            yield from zip(chunk, requests, pool.map(answer, requests), strict=True)
