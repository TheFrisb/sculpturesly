from typing import Any

from django.core.management.base import CommandError, CommandParser
from django.db.models import Exists, OuterRef, Q, QuerySet

from ai.management.commands._batch import ProductBatchCommand, Skip
from ai.providers.base import TextAnswer
from ai.selectors import CATEGORY, FilingRequest, get_filing_request
from ai.services import ProductFiling, read_product_filing
from catalog.models import Attribute, Product, ProductImage
from catalog.services import file_product

SAME = "as it was"


class Command(ProductBatchCommand[FilingRequest]):
    help = (
        "Have the configured text provider file products again: choose each "
        "one's category, or its values of a filterable attribute, from the photo "
        "and the names, and replace what the product has. The copy stays. Takes "
        "every product with a photo that is published or was written."
    )
    done = "filed"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "parts",
            nargs="+",
            metavar="WHAT",
            help="What to choose again: category, or the slug of a filterable "
            "attribute such as material or subject.",
        )
        super().add_arguments(parser)
        parser.add_argument(
            "--skip",
            type=int,
            default=0,
            help="Leave out this many products from the start, to carry on a run "
            "that was stopped.",
        )

    def get_ids(self, *, options: dict[str, Any]) -> list[int]:
        slugs = {part for part in options["parts"] if part != CATEGORY}
        known = Attribute.objects.filter(slug__in=slugs, is_filterable=True)
        unknown = sorted(slugs - set(known.values_list("slug", flat=True)))
        if unknown:
            raise CommandError(
                "WHAT is category or the slug of a filterable attribute, not "
                f"{', '.join(unknown)}."
            )
        if options["skip"] < 0:
            raise CommandError("--skip takes a number of 0 or more.")
        products = self.get_products(options=options).values_list("pk", flat=True)
        end = options["limit"] and options["skip"] + options["limit"]
        return list(products[options["skip"] : end])

    def get_products(self, *, options: dict[str, Any]) -> QuerySet[Product]:
        """Return the published or written products with a photo, oldest first."""
        products = Product.objects.filter(
            Q(is_published=True) | ~Q(writer="")
        ).order_by("pk")
        if options["sku"]:
            return self.by_sku(products=products, skus=options["sku"])
        return products.filter(
            Exists(ProductImage.objects.filter(product=OuterRef("pk")))
        )

    def get_request(
        self, *, product: Product, options: dict[str, Any]
    ) -> FilingRequest:
        return get_filing_request(product=product, parts=options["parts"])

    def store(
        self, *, request: FilingRequest, answer: TextAnswer, writer: str, options: dict
    ) -> Skip:
        filing = read_product_filing(request=request, answer=answer)
        self.counts["uncategorised"] += bool(request.categories) and (
            filing.category is None
        )
        self.note_missing(text=filing.missing)
        changes = _changes(request=request, filing=filing)
        if options["dry_run"]:
            return "drafted", changes
        if changes == SAME:
            return "same", ""
        file_product(
            product=request.product,
            category=filing.category,
            values=filing.values,
            attributes=request.attributes,
        )
        return "filed", changes

    def report(self, *, name: str, options: dict[str, Any]) -> None:
        super().report(name=name, options=options)
        self.stdout.write(f"Left as they were: {self.counts['same']}")
        if CATEGORY in options["parts"]:
            self.stdout.write(f"No category fitted: {self.counts['uncategorised']}")


def _changes(*, request: FilingRequest, filing: ProductFiling) -> str:
    """Return what a filing changes on its product, such as "bronze → fountains"."""
    product = request.product
    changes = []
    if filing.category is not None and filing.category.pk != product.category_id:
        old = product.category.slug if product.category else "-"
        changes.append(f"{old} → {filing.category.slug}")
    current = set(product.attribute_values.values_list("pk", flat=True))
    chosen = {value.pk for value in filing.values}
    for slug, offered in request.choices.items():
        old, new = (
            ", ".join(sorted(v.name for v in offered.values() if v.pk in pks)) or "-"
            for pks in (current, chosen)
        )
        if old != new:
            changes.append(f"{slug}: {old} → {new}")
    return "; ".join(changes) or SAME
