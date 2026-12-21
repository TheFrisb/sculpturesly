from itertools import groupby
from typing import Any

from django.core.management.base import CommandParser
from django.db.models import Exists, OuterRef, Q, QuerySet

from ai.management.commands._batch import ProductBatchCommand, Skip
from ai.providers.base import TextAnswer
from ai.selectors import TagRequest, get_tag_request
from ai.services import read_product_tags
from catalog.models import Product, ProductImage
from tagging.models import ProductTag
from tagging.services import set_product_tags


class Command(ProductBatchCommand[TagRequest]):
    help = (
        "Have the configured text provider tag products from their photo and "
        "names: material, subject, object, style, theme, colour and use, in its "
        "own words. Tags are for the admin only. Takes every product with a photo "
        "that is published or was written and that the model has not tagged yet. "
        "Safe to stop and run again."
    )
    done = "tagged"

    def add_arguments(self, parser: CommandParser) -> None:
        super().add_arguments(parser)
        parser.add_argument(
            "--force",
            action="store_true",
            help="Also products the model tagged before; its tags are replaced and "
            "the ones given by hand stay.",
        )

    def get_products(self, *, options: dict[str, Any]) -> QuerySet[Product]:
        """Return the products to tag, oldest first."""
        products = Product.objects.filter(
            Q(is_published=True) | ~Q(writer="")
        ).order_by("pk")
        if options["sku"]:
            products = self.by_sku(products=products, skus=options["sku"])
        else:
            products = products.filter(
                Exists(ProductImage.objects.filter(product=OuterRef("pk")))
            )
        if options["force"]:
            return products
        tagged = ProductTag.objects.filter(
            product=OuterRef("pk"), source=ProductTag.Source.MODEL
        )
        return products.filter(~Exists(tagged))

    def get_request(self, *, product: Product, options: dict[str, Any]) -> TagRequest:
        return get_tag_request(product=product)

    def store(
        self, *, request: TagRequest, answer: TextAnswer, writer: str, options: dict
    ) -> Skip:
        tags = read_product_tags(request=request, answer=answer).tags
        self.counts["tags"] += len(tags)
        if options["dry_run"]:
            return "drafted", f"\n{_draft(tags)}"
        set_product_tags(
            product=request.product, tags=tags, source=ProductTag.Source.MODEL
        )
        return "tagged", f"{len(tags)} tags"

    def report(self, *, name: str, options: dict[str, Any]) -> None:
        super().report(name=name, options=options)
        self.stdout.write(f"Tags given: {self.counts['tags']}")


def _draft(tags: list[tuple[str, str]]) -> str:
    """Return tags as indented lines, one kind per line."""
    return "\n".join(
        f"    {kind}: {', '.join(name for _, name in names)}"
        for kind, names in groupby(tags, key=lambda tag: tag[0])
    )
