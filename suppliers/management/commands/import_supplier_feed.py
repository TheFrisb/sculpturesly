from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError, CommandParser

from suppliers.models import SupplierFeed, SupplierItem
from suppliers.services import import_feed
from transfer.remote import RemoteError, send_feed


class Command(BaseCommand):
    help = (
        "Import a supplier feed file into the supplier items and update the stock "
        "of the items that have a product. No product is made."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("slug")
        parser.add_argument("file", type=Path)
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Import, report and undo everything. The rows it touches stay "
            "locked until it ends, so a checkout of one of those pieces waits: "
            "run it on a development machine, not on the live shop.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Allow deactivating a large share of the feed's items.",
        )
        parser.add_argument(
            "--push",
            action="store_true",
            help="After the import here succeeds, send the same file to production, "
            "which imports it in its worker.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options["push"] and options["dry_run"]:
            raise CommandError("--push cannot be combined with --dry-run.")
        try:
            feed = SupplierFeed.objects.get(slug=options["slug"])
        except SupplierFeed.DoesNotExist:
            raise CommandError(f"Unknown feed {options['slug']}.") from None
        try:
            with options["file"].open("rb") as source:
                run = import_feed(
                    feed=feed,
                    source=source,
                    dry_run=options["dry_run"],
                    force=options["force"],
                )
        except OSError as exc:
            raise CommandError(f"Cannot read {options['file']}: {exc}.") from exc
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc
        self.stdout.write(
            f"{feed.slug}: {run.status} created={run.created_count} "
            f"updated={run.updated_count} unchanged={run.unchanged_count} "
            f"skipped={run.skipped_count} deactivated={run.deactivated_count} "
            f"invalid={run.invalid_count} price_warnings={len(run.price_warnings)}"
        )
        for warning in run.price_warnings:
            self.stdout.write(warning)
        if options["dry_run"]:
            return
        undecided = SupplierItem.objects.filter(
            supplier_id=feed.supplier_id,
            status=SupplierItem.Status.UNDECIDED,
            is_active=True,
        ).count()
        self.stdout.write(f"Items waiting for a decision in the admin: {undecided}")
        if options["push"]:
            try:
                send_feed(
                    slug=feed.slug,
                    content=options["file"].read_bytes(),
                    force=options["force"],
                )
            except (OSError, RemoteError) as exc:
                raise CommandError(f"Not sent to production: {exc}") from exc
            self.stdout.write(
                "Sent to production; its import runs in the worker and reports to "
                "the run list and Discord."
            )
