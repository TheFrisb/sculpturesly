from collections import Counter
from itertools import islice
from typing import Any

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError, CommandParser

from suppliers.models import SupplierItem
from transfer.remote import RemoteError, send_item, send_photo
from transfer.selectors import ChangedItem, get_pushable_items, iter_changed_items

MAX_IN_A_ROW = 5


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
        items = get_pushable_items(skus=options["sku"], unwritten=options["unwritten"])
        changed = iter_changed_items(items=items, unchanged=options["all"])
        pending = list(islice(changed, options["limit"]))
        counts: Counter[str] = Counter()
        in_a_row: Counter[str] = Counter()
        stopped = ""
        try:
            for position, change in enumerate(pending, start=1):
                bundle = change.bundle
                if options["dry_run"]:
                    outcome, note = "pending", _summary(bundle)
                else:
                    outcome, note = self._push(change=change, force=options["force"])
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

    def _push(self, *, change: ChangedItem, force: bool) -> tuple[str, str]:
        """Send one item and remember what the other side then has.

        An item that was applied in part is remembered as the base of the next
        push, but still counts as changed, so that push sends it again.

        Returns:
            The outcome and a note for the item's line.
        """
        try:
            answer = self._send(
                bundle=change.bundle, base=change.item.base_digest, force=force
            )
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
        remembered = {"base_digest": answer.get("digest", "")}
        if answer.get("complete"):
            remembered["pushed_digest"] = change.digest
        SupplierItem.objects.filter(pk=change.item.pk).update(**remembered)
        return "sent" if answer.get("complete") else "incomplete", note

    def _send(
        self, *, bundle: dict[str, Any], base: str, force: bool
    ) -> dict[str, Any]:
        """Send the bundle, and once more after the photo files the other side asks for.

        Raises:
            RemoteError: when the other side refuses or cannot be reached.
            OSError: when a photo file cannot be read here.
        """
        try:
            return send_item(bundle=bundle, base=base, force=force)
        except RemoteError as exc:
            if exc.code != "missing_photos":
                raise
            asked = set(exc.data.get("missing", []))
        product = bundle["product"] or {}
        for row in product.get("images", []):
            if row["name"] in asked:
                with default_storage.open(row["name"], "rb") as file:
                    send_photo(name=row["name"], content=file.read())
        return send_item(bundle=bundle, base=base, force=force)


def _summary(bundle: dict[str, Any]) -> str:
    """Return what a bundle carries in a few words."""
    product = bundle["product"]
    if product is None:
        return f"({bundle['status']})"
    photos = len(product["images"])
    return f'({bundle["status"]}, "{product["name"]}", {photos} photos)'
