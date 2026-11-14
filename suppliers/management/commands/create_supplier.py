from typing import ClassVar

from common.commands import PromptedCreateCommand
from suppliers.models import Supplier


class Command(PromptedCreateCommand):
    help = "Create a supplier by answering prompts."
    model = Supplier
    fields = ("name", "slug", "code", "email", "country", "priority", "is_active")
    hints: ClassVar[dict[str, str]] = {
        "code": "short unique code, e.g. BK",
        "country": "2-letter code, e.g. NL",
        "priority": "lower is preferred when several suppliers stock a variant",
    }
