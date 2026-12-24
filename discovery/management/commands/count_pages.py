from typing import Any

from django.core.management.base import BaseCommand

from catalog.models import Category, Collection
from discovery.services import count_pages


class Command(BaseCommand):
    help = (
        "Count the pieces in stock on every category and collection page, as the "
        "worker does every night, and list the pages. A page joins the menus with ten "
        "pieces in stock and leaves them below six."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        result = count_pages()
        for title, pages in (
            ("Categories", Category.objects.filter(is_active=True)),
            ("Collections", Collection.objects.filter(is_published=True)),
        ):
            self.stdout.write(self.style.MIGRATE_HEADING(title))
            for page in pages:
                state = "" if page.is_open else "  not in the menus"
                self.stdout.write(f"{page.stock_count:5}  {page.name}{state}")
        for verb, names in (("Opened", result.opened), ("Closed", result.closed)):
            if names:
                self.stdout.write(self.style.SUCCESS(f"{verb}: {', '.join(names)}."))
