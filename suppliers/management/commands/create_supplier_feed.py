from typing import ClassVar

from common.commands import PromptedCreateCommand
from suppliers.models import SupplierFeed


class Command(PromptedCreateCommand):
    help = "Create a supplier feed by answering prompts."
    model = SupplierFeed
    fields = (
        "supplier",
        "name",
        "slug",
        "parser",
        "product_type",
        "sku_prefix",
        "price_multiplier",
        "priority",
    )
    hints: ClassVar[dict[str, str]] = {
        "sku_prefix": "e.g. BK-, the same for every feed of one supplier",
        "price_multiplier": "retail price = cost x this, e.g. 2.5",
        "priority": "lower wins a sku shared with another feed",
    }
