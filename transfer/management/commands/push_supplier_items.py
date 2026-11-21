from collections import Counter
from typing import Any

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import Q, QuerySet

from suppliers.models import SupplierItem
from transfer.remote import RemoteError, send_item, send_photo
from transfer.selectors import get_bundle_digest, get_bundle_items, get_item_bundle

MAX_IN_A_ROW = 5
Status = SupplierItem.Status


class Command(BaseCommand):
    help = (
        "Send supplier item decisions, and the copy and photos of the accepted "
        "items' products, to the installation at TRANSFER_REMOTE_URL. Takes "
        "rejected items and accepted items whose product has a description, and "
        "sends those that changed since they were last sent. Nothing is published "
        "there. Safe to stop and run again."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--sku",
            action="append",
            default=[],
            help="Only the item with this supplier SKU, described or not; repeatable.",
        )
        parser.add_argument(
            "--unwritten",
            action="store_true",
            help="Also accepted items whose product has no description yet.",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            help="Also items that did not change since they were last sent.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Replace copy and photos that were changed on the other side.",
        )
        parser.add_argument("--limit", type=int, help="Stop after this many items.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print what would be sent; send nothing.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if (options["limit"] or 1) < 1:
            raise CommandError("--limit takes a number of 1 or more.")
        pending = []
        for item in self._items(options=options).iterator(chunk_size=500):
            bundle = get_item_bundle(item=item)
            digest = get_bundle_digest(bundle=bundle)
            if options["all"] or digest != item.pushed_digest:
                pending.append((item, bundle, digest))
            if len(pending) == options["limit"]:
                break
        counts: Counter[str] = Counter()
        in_a_row: Counter[str] = Counter()
        stopped = ""
        try:
            for position, (item, bundle, digest) in enumerate(pending, start=1):
                if options["dry_run"]:
                    outcome, note = "pending", _summary(bundle)
                else:
                    outcome, note = self._push(
                        item=item, bundle=bundle, digest=digest, force=options["force"]
                    )
                self.stdout.write(
                    f"[{position}/{len(pending)}] {bundle['supplier']} "
                    f"{bundle['sku']}: {outcome} {note}".rstrip()
                )
                counts[outcome] += 1
                in_a_row = Counter({outcome: in_a_row[outcome] + 1})
                if in_a_row["failed"] >= MAX_IN_A_ROW:
                    stopped = f"Stopped after {MAX_IN_A_ROW} failures in a row."
                    break
                if in_a_row["unknown"] >= MAX_IN_A_ROW:
                    stopped = (
                        "Stopped: the other side does not have these items. Send "
                        "it the feed first, with import_supplier_feed --push."
                    )
                    break
        except KeyboardInterrupt:
            stopped = "Stopped; run it again to carry on."
        self.stdout.write(
            " ".join(
                f"{outcome}={counts[outcome]}"
                for outcome in (
                    "pending" if options["dry_run"] else "sent",
                    "incomplete",
                    "kept",
                    "unknown",
                    "failed",
                )
            )
        )
        if stopped:
            raise CommandError(stopped)
        if counts["failed"]:
            raise CommandError("Some items failed; see the lines above.")

    def _items(self, *, options: dict[str, Any]) -> QuerySet[SupplierItem]:
        """Return the decided items to consider, oldest first."""
        items = get_bundle_items().order_by("pk")
        rejected = Q(status=Status.REJECTED, stock__isnull=True)
        accepted = Q(status=Status.ACCEPTED, stock__isnull=False)
        if options["sku"]:
            return items.filter(rejected | accepted, sku__in=options["sku"])
        if not options["unwritten"]:
            accepted &= ~Q(stock__variant__product__description="")
        return items.filter(rejected | accepted)

    def _push(
        self, *, item: SupplierItem, bundle: dict[str, Any], digest: str, force: bool
    ) -> tuple[str, str]:
        """Send one item and remember it when it was applied in full.

        Returns:
            The outcome and a note for the item's line.
        """
        try:
            answer = self._send(bundle=bundle, force=force)
        except RemoteError as exc:
            if exc.code == "unknown_item":
                return "unknown", "(not on the other side)"
            return "failed", f"({exc})"
        except OSError as exc:
            return "failed", f"({type(exc).__name__}: {exc})"
        notes = "; ".join(answer.get("notes", []))
        note = f"({notes})" if notes else ""
        if answer.get("result") == "kept":
            return "kept", note
        if not answer.get("complete"):
            return "incomplete", note
        SupplierItem.objects.filter(pk=item.pk).update(pushed_digest=digest)
        return "sent", note

    def _send(self, *, bundle: dict[str, Any], force: bool) -> dict[str, Any]:
        """Send the bundle, and once more after the photo files the other side asks for.

        Raises:
            RemoteError: when the other side refuses or cannot be reached.
            OSError: when a photo file cannot be read here.
        """
        try:
            return send_item(bundle=bundle, force=force)
        except RemoteError as exc:
            if exc.code != "missing_photos":
                raise
            asked = set(exc.data.get("missing", []))
        product = bundle["product"] or {}
        for row in product.get("images", []):
            if row["name"] in asked:
                with default_storage.open(row["name"], "rb") as file:
                    send_photo(name=row["name"], content=file.read())
        return send_item(bundle=bundle, force=force)


def _summary(bundle: dict[str, Any]) -> str:
    """Return what a bundle carries in a few words."""
    product = bundle["product"]
    if product is None:
        return f"({bundle['status']})"
    photos = len(product["images"])
    return f'({bundle["status"]}, "{product["name"]}", {photos} photos)'
