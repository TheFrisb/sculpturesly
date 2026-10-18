import argparse
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from suppliers.models import SupplierFeed
from suppliers.services import import_feed


class Command(BaseCommand):
    help = "Import a supplier feed file into the catalog and supplier stock."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("slug")
        parser.add_argument("file", type=argparse.FileType("rb"))
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument(
            "--force",
            action="store_true",
            help="Allow deactivating a large share of the feed's stock.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            feed = SupplierFeed.objects.get(slug=options["slug"])
        except SupplierFeed.DoesNotExist:
            raise CommandError(f"Unknown feed {options['slug']}.") from None
        try:
            with options["file"] as source:
                run = import_feed(
                    feed=feed,
                    source=source,
                    dry_run=options["dry_run"],
                    force=options["force"],
                )
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        self.stdout.write(
            f"{feed.slug}: {run.status} created={run.created_count} "
            f"updated={run.updated_count} unchanged={run.unchanged_count} "
            f"deactivated={run.deactivated_count} invalid={run.invalid_count} "
            f"price_warnings={len(run.price_warnings)}"
        )
        for warning in run.price_warnings:
            self.stdout.write(warning)
