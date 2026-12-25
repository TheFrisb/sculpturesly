import json
import logging
import tarfile
import time
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import DEFAULT_DB_ALIAS, connection, connections
from django.db.backends.postgresql.base import DatabaseWrapper
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.models import FileField
from django.template.defaultfilters import filesizeformat
from django.utils import timezone
from django.utils.text import Truncator
from huey.contrib.djhuey import HUEY
from redis.exceptions import RedisError
from rich.console import Console
from rich.markup import escape
from rich.progress import (
    BarColumn,
    Progress,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from catalog.models import ProductImage
from transfer import pull
from transfer.checks import LOCAL_HOSTS
from transfer.pull import PullError, Server
from transfer.selectors import (
    get_content_models,
    get_edit_counts,
    get_pushable_items,
    get_undecided_again_items,
    iter_changed_items,
)

logger = logging.getLogger(__name__)
LISTED_ITEMS = 20
BAR_WIDTH = 22
DETAIL_WIDTH = 34
SUMMARY = {
    "catalog_product": "Products",
    "catalog_productimage": "Product photos",
    "catalog_category": "Categories",
    "catalog_collection": "Collections",
    "suppliers_supplieritem": "Supplier items",
    "suppliers_supplierfeedrun": "Supplier syncs",
    "suppliers_stockmovement": "Stock changes",
    "shipping_shippingrate": "Shipping rates",
    "content_story": "Product stories",
    "content_post": "Journal stories",
    "discounts_voucher": "Vouchers",
    "reviews_review": "Reviews",
}


class Command(BaseCommand):
    help = (
        "Replace the local database's content with production's and fetch its media "
        "files, over SSH. Customers, orders and accounts stay on production. The "
        "database that was here is kept; --undo brings it back."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--undo",
            action="store_true",
            help="Go back to the database from before the last pull; again to return.",
        )
        parser.add_argument(
            "--file",
            type=Path,
            help="Load this dump, made by an earlier pull, and contact no server.",
        )
        parser.add_argument(
            "--skip-media", action="store_true", help="Leave the media files alone."
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Also when work here was not pushed yet or tasks are waiting.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        self.console = Console(soft_wrap=True)
        if not settings.DEBUG:
            raise CommandError(
                "This replaces the database; it runs with DEBUG on only."
            )
        if settings.DATABASES["default"]["HOST"] not in LOCAL_HOSTS:
            raise CommandError("DJANGO_DB_HOST is not this machine.")
        self.is_swapped = False
        try:
            if options["undo"]:
                self._undo(force=options["force"])
            else:
                self._pull(
                    file=options["file"],
                    media=not options["skip_media"] and options["file"] is None,
                    force=options["force"],
                )
        except PullError as exc:
            raise CommandError(str(exc)) from exc
        except KeyboardInterrupt:
            raise CommandError(
                "Stopped after the swap: the other database is in use now, and --undo "
                "goes back."
                if self.is_swapped
                else "Stopped; the local database is as it was."
            ) from None

    def _undo(self, *, force: bool) -> None:
        """Swap the current database with the one from before the last pull."""
        pull.check_programs("docker")
        self._check_tasks(force=force)
        close_connections()
        pull.swap_back()
        self.is_swapped = True
        logger.info("Pull undone")
        self.console.print(
            "[green]Done.[/] The earlier database is back; run this again to return. "
            "Restart runserver and the worker."
        )

    def _pull(self, *, file: Path | None, media: bool, force: bool) -> None:
        """Run every pull step; only the last one replaces the current database."""
        started = time.monotonic()
        with TemporaryDirectory(prefix="pull-") as name:
            folder = Path(name)
            server = None
            if file is None:
                server = Server(
                    host=settings.TRANSFER_SSH_HOST,
                    path=settings.TRANSFER_SSH_PATH.rstrip("/"),
                    folder=folder,
                )
            self._check(server=server, file=file, media=media, force=force)
            originals = get_originals()
            close_connections()
            total = 4 + media if server else 3
            with Steps(console=self.console, total=total) as steps:
                try:
                    if server:
                        file = self._download(server=server, steps=steps)
                    assert file is not None
                    manifest = read_manifest(file=file, folder=folder)
                    made_at = manifest["made_at"][:16].replace("T", " ")
                    steps.say(f"The dump is from {made_at} UTC.")
                    steps.say(
                        f"Not copied, {len(manifest['empty'])} tables: "
                        + ", ".join(manifest["empty"]),
                        style="dim",
                    )
                    copied = 0
                    if server and media:
                        copied = self._copy_media(server=server, steps=steps)
                    self._restore(folder=folder, steps=steps)
                    (folder / pull.ORIGINALS_FILE).write_text(json.dumps(originals))
                    with steps.step("Finish") as step:
                        step.update("loading the rest and migrating")
                        pull.finish_restore(folder=folder, on_line=steps.say)
                    with steps.step("Swap") as step:
                        step.update("the new database is in use")
                        pull.swap_in(pulled_at=timezone.now())
                        self.is_swapped = True
                        pull.drop_database(pull.SPARE)
                finally:
                    pull.drop_database(pull.INCOMING)
                    if server:
                        server.close()
        seconds = round(time.monotonic() - started)
        counts = manifest["counts"]
        logger.info(
            "Content pulled in %s s: %s products, %s supplier items, %s files copied",
            seconds,
            counts["catalog_product"],
            counts["suppliers_supplieritem"],
            copied,
        )
        self._summarize(counts=counts, copied=copied, media=media, seconds=seconds)

    def _check(
        self, *, server: Server | None, file: Path | None, media: bool, force: bool
    ) -> None:
        """Check that the pull can run and would not discard unpushed local work.

        Raises:
            PullError: when a check fails.
        """
        if file and not file.is_file():
            raise PullError(f"There is no file {file}.")
        programs = ["docker"]
        if server:
            programs += ["ssh", "rsync"] if media else ["ssh"]
            if not server.host:
                raise PullError("Set TRANSFER_SSH_HOST in .env, e.g. sammy@SERVER_IP.")
        pull.check_programs(*programs)
        pull.check_database()
        self._check_tasks(force=force)
        if not force:
            self._check_work()
        if server:
            self.console.print(f"Connecting to {escape(server.host)} …")
            server.connect(media=media)

    def _check_tasks(self, *, force: bool) -> None:
        """Check that no tasks are queued in Redis, since they refer to rows by id.

        With force, queued tasks are deleted instead.

        Raises:
            PullError: when tasks are queued or Redis is unreachable.
        """
        if HUEY is None or HUEY.immediate:
            return
        try:
            waiting = HUEY.pending_count() + HUEY.scheduled_count()
            if waiting and force:
                HUEY.storage.flush_queue()
                HUEY.storage.flush_schedule()
                self.console.print(f"[yellow]Deleted {waiting} waiting tasks.[/]")
                return
        except RedisError as exc:
            raise PullError(f"Redis cannot be reached: {exc}") from exc
        if waiting:
            raise PullError(
                f"{waiting} tasks are waiting for the worker. Let make worker finish "
                "them, or delete them with --force."
            )

    def _check_work(self) -> None:
        """Check for unpushed supplier items and print a warning about other edits.

        Raises:
            PullError: when items are unpushed or a migration is not applied.
        """
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise PullError(
                "The local database misses migrations, so work in it cannot be "
                "looked for. Run manage.py migrate, or replace it with --force."
            )
        changes = [
            f"{change.item.sku} ({change.bundle['status']})"
            for items in (
                get_pushable_items(unwritten=True),
                get_undecided_again_items(),
            )
            for change in iter_changed_items(items=items)
        ]
        if changes:
            more = len(changes) - LISTED_ITEMS
            raise PullError(
                f"{len(changes)} supplier items have work that production does not "
                f"have:\n  {', '.join(changes[:LISTED_ITEMS])}"
                + (f" and {more} more" if more > 0 else "")
                + "\nSend it with make push (--unwritten adds products without a "
                "description; a decision taken back, undecided here, is never sent), "
                "or replace it with --force."
            )
        pulled_at = pull.get_pulled_at()
        if pulled_at and (counts := get_edit_counts(since=pulled_at)):
            edits = ", ".join(f"{count} {name}" for name, count in counts.items())
            self.console.print(
                f"[yellow]Saved here since the last pull: {escape(edits)}. What was "
                f"not pushed is then only in {pull.PREVIOUS}, until the next pull.[/]"
            )

    def _download(self, *, server: Server, steps: "Steps") -> Path:
        """Download a dump to DUMP_ROOT and return its path."""
        pull.DUMP_ROOT.mkdir(mode=0o700, exist_ok=True)
        target = pull.DUMP_ROOT / "content.tar"
        with steps.step("Dump") as step:
            step.update("the server is dumping")
            size = server.download_dump(
                target=target,
                on_progress=lambda done, total: step.update(
                    f"{filesizeformat(done)} of {filesizeformat(total)}{step.speed()}",
                    done=done,
                    total=total,
                ),
            )
        steps.say(f"Saved {target.relative_to(settings.BASE_DIR)}, {size:,} bytes.")
        return target

    def _copy_media(self, *, server: Server, steps: "Steps") -> int:
        """Copy new and changed media files and return their number."""
        with steps.step("Photos") as step:
            step.update("comparing files")
            copied, complete = server.copy_media(
                target=Path(settings.MEDIA_ROOT),
                on_progress=lambda done, total, speed: step.update(
                    f"{done:,} of {total:,} files, {speed}", done=done, total=total
                ),
            )
            step.update(f"{copied:,} files copied")
        if not complete:
            steps.say(
                "Some files were deleted on the server while copying.", style="yellow"
            )
        return copied

    def _restore(self, *, folder: Path, steps: "Steps") -> None:
        """Restore the dump into the INCOMING database."""
        with steps.step("Restore") as step:
            step.update("creating the database")
            pull.restore_dump(
                path=folder / pull.DUMP_FILE,
                on_progress=lambda done, total, name: step.update(
                    name.replace("public.", "").replace('"', ""),
                    done=done,
                    total=total,
                ),
            )
            step.update("database complete")

    def _summarize(
        self, *, counts: dict[str, int], copied: int, media: bool, seconds: int
    ) -> None:
        """Print row counts, missing media files and the follow-up steps."""
        table = Table(show_header=False, box=None)
        for name, label in SUMMARY.items():
            table.add_row(label, f"{counts[name]:,}")
        if media:
            table.add_row("Files copied", f"{copied:,}")
        self.console.print(table)
        missing = find_missing_files()
        if missing:
            self.console.print(
                f"[yellow]{len(missing)} images are not in media/, such as "
                f"{escape(missing[0])}.[/]"
            )
        self.console.print(
            f"[green]Done in {seconds} s.[/] Restart runserver and the worker. The "
            "admin's username and password are admin. "
            'To go back: make pull ARGS="--undo"'
        )


class Steps:
    """Terminal progress of a pull: one bar per step, with messages above.

    Without a terminal, prints a line at the start and end of each step.
    """

    def __init__(self, *, console: Console, total: int) -> None:
        self.console = console
        self.total = total
        self.started = 0
        self.progress = Progress(
            TextColumn("{task.description}"),
            BarColumn(bar_width=BAR_WIDTH),
            TextColumn("{task.fields[detail]}", markup=False),
            TimeElapsedColumn(),
            console=console,
            disable=not console.is_terminal,
        )

    def __enter__(self) -> Self:
        self.progress.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.progress.stop()

    def say(self, text: str, *, style: str | None = None) -> None:
        """Print a line above the bars."""
        self.console.print(text, style=style, markup=False, highlight=False)

    @contextmanager
    def step(self, name: str) -> Generator["Step"]:
        """Show the next step during the block; complete it unless the block raises."""
        self.started += 1
        label = f"[{self.started}/{self.total}] {name}"
        if not self.console.is_terminal:
            self.say(f"{label} …")
        task = self.progress.add_task(escape(label), total=None, detail="")
        step = Step(progress=self.progress, task=task)
        yield step
        step.finish()
        if not self.console.is_terminal:
            self.say(f"{label}: {step.detail or 'done'}")


@dataclass
class Step:
    """Progress bar of one step, indeterminate until update receives a total."""

    progress: Progress
    task: TaskID
    detail: str = ""

    def update(
        self, detail: str, *, done: int | None = None, total: int | None = None
    ) -> None:
        """Set the text beside the bar and, when given, its progress."""
        self.detail = detail
        shown = f"{Truncator(detail).chars(DETAIL_WIDTH):<{DETAIL_WIDTH}}"
        self.progress.update(self.task, detail=shown, completed=done, total=total)

    def speed(self) -> str:
        """Return the formatted bytes per second, or "" before the first measurement."""
        speed = self.progress.tasks[self.task].speed
        return f", {filesizeformat(speed)}/s" if speed else ""

    def finish(self) -> None:
        """Fill the bar."""
        total = self.progress.tasks[self.task].total or 1
        self.progress.update(self.task, completed=total, total=total)


def read_manifest(*, file: Path, folder: Path) -> dict[str, Any]:
    """Extract a dump into folder and return its manifest.

    Raises:
        PullError: when the file is not a valid dump or contains migrations that
            this checkout lacks.
    """
    try:
        with tarfile.open(file) as tar:
            tar.extractall(folder, filter="data")
        manifest = json.loads((folder / pull.MANIFEST_FILE).read_text())
    except (tarfile.TarError, OSError, ValueError) as exc:
        raise PullError(f"{file} is not a dump of dump_content: {exc}") from exc
    known = MigrationLoader(None).disk_migrations
    unknown = [
        f"{app}.{name}"
        for app, name in manifest["migrations"]
        if (app, name) not in known
    ]
    if unknown:
        raise PullError(
            "Production runs migrations that this checkout does not have: "
            f"{', '.join(unknown)}. Run git pull first."
        )
    return manifest


def get_originals() -> dict[str, str]:
    """Map the storage name of each enlarged photo to that of its original."""
    if ProductImage._meta.db_table not in connection.introspection.table_names():
        return {}
    photos = ProductImage.objects.exclude(original="")
    return dict(photos.values_list("image", "original"))


def find_missing_files() -> list[str]:
    """Return the files referenced by content models that are missing from storage."""
    names: Counter[str] = Counter()
    for model in get_content_models():
        for field in model._meta.local_concrete_fields:
            if isinstance(field, FileField):
                rows = model._default_manager.exclude(**{field.name: ""})
                names.update(rows.values_list(field.name, flat=True))
    return [name for name in names if not default_storage.exists(name)]


def close_connections() -> None:
    """Close this process's connections and pool so that databases can be renamed."""
    database = connections[DEFAULT_DB_ALIAS]
    database.close()
    if isinstance(database, DatabaseWrapper):
        database.close_pool()
