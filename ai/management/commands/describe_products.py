from typing import Any

from django.core.management.base import CommandError, CommandParser
from django.db.models import Exists, OuterRef, Q, QuerySet

from ai.management.commands._batch import ProductBatchCommand, Skip
from ai.providers.base import TextAnswer
from ai.selectors import CATEGORY, CopyRequest, get_copy_request
from ai.services import WrittenCopy, read_product_copy
from catalog.models import (
    Attribute,
    Product,
    ProductAttributeValue,
    ProductImage,
)
from catalog.services import replace_product_copy


class Command(ProductBatchCommand[CopyRequest]):
    help = (
        "Have the configured text provider write each product's name, description "
        "and alt text from its photo, and pick its category and attribute values. "
        "Takes unpublished products that were not written yet unless told "
        "otherwise. Nothing is published. Safe to stop and run again."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        super().add_arguments(parser)
        parser.add_argument(
            "--published",
            action="store_true",
            help="Only published products: their empty fields are filled and their "
            "names stay. A product named with --sku is taken published or not.",
        )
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

    def get_ids(self, *, options: dict[str, Any]) -> list[int]:
        if options["sku"] and not options["force"] and not options["gaps"]:
            named = self.get_products(options={**options, "force": True})
            written = named.exclude(writer="").count()
            if written:
                self.stdout.write(
                    f"Left alone because written before: {written}. Add --force "
                    "to write them again."
                )
        return super().get_ids(options=options)

    def get_products(self, *, options: dict[str, Any]) -> QuerySet[Product]:
        """Return the products to describe, oldest first."""
        products = Product.objects.order_by("pk")
        if options["sku"]:
            products = self.by_sku(products=products, skus=options["sku"])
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

    def get_request(self, *, product: Product, options: dict[str, Any]) -> CopyRequest:
        return get_copy_request(product=product)

    def store(
        self, *, request: CopyRequest, answer: TextAnswer, writer: str, options: dict
    ) -> Skip:
        written = read_product_copy(request=request, answer=answer)
        self.counts["uncategorised"] += written.copy.category is None
        self.note_missing(text=written.missing)
        if options["dry_run"]:
            return "drafted", f"\n{_draft(written)}"
        product = replace_product_copy(
            product=request.product,
            image=request.image,
            copy=written.copy,
            writer=writer,
            force=options["force"],
        )
        kept = "" if product.name == written.copy.name else ", name kept"
        return "written", f'"{product.name}"{kept}'

    def report(self, *, name: str, options: dict[str, Any]) -> None:
        super().report(name=name, options=options)
        if self.counts["drafted" if options["dry_run"] else self.done]:
            self.stdout.write(f"No category fitted: {self.counts['uncategorised']}")

    def _gaps(self, names: list[str]) -> Q:
        """Return the condition that a product lacks any of the named things."""
        condition = Q()
        for name in names:
            if name == CATEGORY:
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
