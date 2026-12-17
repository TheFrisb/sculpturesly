from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import Q

from catalog.models import Product
from catalog.services import set_products_adult

ADULT_PATTERN = (
    r"erotic|\mphall|\mfallus|\moral\M|\m(three|tree)some\M|\msex\M|\mporn"
    r"|\mkama ?sutra"
)
TEXT_FIELDS = ("name", "original_name", "description", "long_description")


class Command(BaseCommand):
    help = (
        "Mark as adult every product whose name or description says it is erotic, "
        "and the products with the given slugs, which leaves them out of listings, "
        "search, the sitemap and the Meta and TikTok feeds. Run with --dry-run first."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "slugs", nargs="*", help="Slugs of more products to mark, by hand."
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="List the products, mark none."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        slugs = set(options["slugs"])
        missing = slugs - set(
            Product.objects.filter(slug__in=slugs).values_list("slug", flat=True)
        )
        if missing:
            raise CommandError(f"No product has the slug: {', '.join(sorted(missing))}")
        matching = Q(slug__in=slugs)
        for field in TEXT_FIELDS:
            matching |= Q(**{f"{field}__iregex": ADULT_PATTERN})
        products = Product.objects.filter(matching).order_by("pk")
        for product in products:
            marked = "  (already marked)" if product.is_adult else ""
            self.stdout.write(f"{product.pk}  {product.slug}  {product.name}{marked}")
        if options["dry_run"]:
            self.stdout.write(f"{products.count()} products match; none marked.")
            return
        count = set_products_adult(products=products, is_adult=True)
        self.stdout.write(self.style.SUCCESS(f"Marked {count} products as adult."))
