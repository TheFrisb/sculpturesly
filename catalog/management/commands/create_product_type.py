from catalog.models import ProductType
from common.commands import PromptedCreateCommand


class Command(PromptedCreateCommand):
    help = "Create a product type by answering prompts."
    model = ProductType
    fields = ("name", "slug", "is_shipping_required")
