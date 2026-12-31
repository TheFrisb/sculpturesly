from typing import Any

from django.db.models import QuerySet

from ai.management.commands._batch import ProductBatchCommand, Skip
from ai.providers.base import TextAnswer
from ai.selectors import TextsRequest, get_texts_request
from ai.services import ProductTexts, ask_for_texts, read_product_texts
from catalog.models import Product
from catalog.services import replace_product_texts


class Command(ProductBatchCommand[TextsRequest]):
    help = (
        "Have the configured text provider write the two descriptions and the alt "
        "text of every published product again, from its photo and its brief in "
        "ai/seed/briefs.json. Names, addresses, categories and filter values are "
        "neither asked for nor changed. The new texts show at once on this machine. "
        "A run starts from the first product again unless --skip is given."
    )
    done = "rewritten"

    def get_products(self, *, options: dict[str, Any]) -> QuerySet[Product]:
        """Return the products to write again, oldest first."""
        products = self.chosen(products=Product.objects.order_by("pk"), options=options)
        return products if options["sku"] else products.filter(is_published=True)

    def get_request(self, *, product: Product, options: dict[str, Any]) -> TextsRequest:
        return get_texts_request(product=product)

    def ask(self, *, request: TextsRequest) -> TextAnswer:
        return ask_for_texts(request=request)

    def store(
        self, *, request: TextsRequest, answer: TextAnswer, writer: str, options: dict
    ) -> Skip:
        texts = read_product_texts(request=request, answer=answer)
        self.counts["unbriefed"] += not request.brief.lead
        self.counts["remarks"] += bool(texts.remarks)
        remarks = "".join(f"\n    ! {remark}" for remark in texts.remarks)
        if options["dry_run"]:
            return (
                "drafted",
                f"\n{_draft(name=request.product.name, texts=texts)}{remarks}",
            )
        replace_product_texts(
            product=request.product,
            image=request.image,
            description=texts.description,
            long_description=texts.long_description,
            alt=texts.alt,
            writer=writer,
        )
        return "rewritten", f'"{request.product.name}"{remarks}'

    def report(self, *, name: str, options: dict[str, Any]) -> None:
        super().report(name=name, options=options)
        self.stdout.write(
            f"Without a lead phrase: {self.counts['unbriefed']}. Not quite as asked, "
            f"marked with ! above: {self.counts['remarks']}"
        )


def _draft(*, name: str, texts: ProductTexts) -> str:
    """Return the texts as indented lines under the product's name."""
    lines = [
        f"name, unchanged: {name}",
        f"description: {texts.description}",
        *(f"  {line}" for line in texts.long_description.split("\n\n")),
        f"alt: {texts.alt}",
    ]
    return "\n".join(f"    {line}" for line in lines)
