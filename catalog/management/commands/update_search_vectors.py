from typing import Any

from django.core.management.base import BaseCommand

from catalog.models import Product
from catalog.services import update_search_vectors


class Command(BaseCommand):
    help = (
        "Rewrite the search index of every product. Run it once after migrating, and "
        "after editing names outside the admin, such as with a seed command."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        count = update_search_vectors(products=Product.objects.all())
        self.stdout.write(self.style.SUCCESS(f"Indexed {count} products."))
