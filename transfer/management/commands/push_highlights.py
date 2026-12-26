import time
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from transfer.remote import RemoteError, fetch_highlights
from transfer.selectors import get_highlight_differences, get_highlights_bundle
from transfer.services import push_highlights

POLL_SECONDS = 5


class Command(BaseCommand):
    help = (
        "Make the installation at TRANSFER_REMOTE_URL highlight what this one does: "
        "every category's headline, texts, photos and lead piece, and the home "
        "page's heroes, piece in focus, selected pieces, rooms, pairs and Good "
        "company. This side decides: edits made there to those rows are replaced, "
        "heroes and pairs it lacks are switched off there, and the other rows it "
        "lacks are removed there. The votes there stay. Sends only the photos the "
        "other side lacks. Safe to run again."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print the rows that differ; send nothing.",
        )
        parser.add_argument(
            "--wait",
            type=int,
            default=900,
            help="Seconds to wait for the other side to apply the rows (900).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        bundle = get_highlights_bundle()
        try:
            remote = fetch_highlights()
            unshared = _list_unshared(source=bundle, target=remote)
            if unshared:
                raise CommandError(
                    "The other side runs another version: only one of the two has "
                    f"{', '.join(unshared)}. Deploy this version there first."
                )
            differences = get_highlight_differences(source=bundle, target=remote)
            if not differences:
                self.stdout.write("The other side already matches.")
                return
            for line in differences:
                self.stdout.write(line)
            if options["dry_run"]:
                self.stdout.write(f"{len(differences)} rows differ; nothing was sent.")
                return
            answer = push_highlights(bundle=bundle)
            for note in answer.get("notes", []):
                self.stdout.write(f"left out: {note}")
            if not answer.get("queued"):
                self.stdout.write("The other side holds everything it can take.")
                return
            self.stdout.write("Sent; waiting for the other side to apply it.")
            left = self._wait(planned=answer["planned"], seconds=options["wait"])
        except RemoteError as exc:
            raise CommandError(f"The other side refused: {exc}") from exc
        except OSError as exc:
            raise CommandError(f"{type(exc).__name__}: {exc}") from exc
        except KeyboardInterrupt as exc:
            raise CommandError(
                "Stopped waiting; the other side carries on. Run it again to check."
            ) from exc
        if left:
            for line in left:
                self.stdout.write(f"still different: {line}")
            raise CommandError(
                f"Not applied after {options['wait']} seconds. Check that the other "
                "side's worker runs and look at its task results, then run it again."
            )
        self.stdout.write("Applied: the other side now matches.")

    def _wait(self, *, planned: dict[str, Any], seconds: int) -> list[str]:
        """Poll the other side until it holds planned; return what still differs.

        A failed request is tried again until the time is up.

        Raises:
            RemoteError: when the last request failed too.
        """
        deadline = time.monotonic() + seconds
        while True:
            is_last = time.monotonic() >= deadline
            try:
                remote = fetch_highlights()
            except RemoteError:
                if is_last:
                    raise
            else:
                left = get_highlight_differences(source=planned, target=remote)
                if is_last or not left:
                    return left
            time.sleep(POLL_SECONDS)


def _list_unshared(*, source: dict[str, Any], target: dict[str, Any]) -> list[str]:
    """Return the sections and fields of two bundles that only one of them has.

    The fields of a section without rows on either side are unknown and left out.
    """
    names = set(source) ^ set(target)
    for section in set(source) & set(target):
        fields = [_list_fields(section=bundle[section]) for bundle in (source, target)]
        if all(fields):
            names |= {f"{section}.{name}" for name in fields[0] ^ fields[1]}
    return sorted(names)


def _list_fields(*, section: list[dict[str, Any]] | dict[str, Any] | None) -> set[str]:
    """Return the names of the fields in a section, which is a list or a single row."""
    rows = section if isinstance(section, list) else [section or {}]
    return {name for row in rows for name in row}
