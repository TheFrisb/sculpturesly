import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, models, transaction
from django.utils import timezone

from discounts.models import Voucher
from orders.models import OrderLine
from reviews.models import Review
from suppliers.models import StockMovement
from suppliers.selectors import is_feed_import_running
from transfer.pull import (
    DUMP_FILE,
    MANIFEST_FILE,
    MOVEMENTS_FILE,
    REVIEWS_FILE,
    VOUCHERS_FILE,
)
from transfer.selectors import get_content_tables

logger = logging.getLogger(__name__)
Reason = StockMovement.Reason
MOVEMENT_FIELDS = (
    "id",
    "stock",
    "quantity_delta",
    "allocated_delta",
    "reason",
    "reference",
    "created_at",
)
VOUCHER_FIELDS = (
    "id",
    "created_at",
    "last_updated_at",
    "code",
    "kind",
    "value",
    "min_subtotal",
    "starts_at",
    "ends_at",
    "usage_limit",
    "usage_limit_per_user",
    "email",
    "is_active",
)


class Command(BaseCommand):
    help = (
        "Write the store's content to standard output, for pull_content on a "
        "development machine: a line with the size in bytes, then a tar file. "
        "Nothing about customers, orders or accounts is in it."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        if sys.stdout.isatty():
            raise CommandError("This writes a file; send it somewhere with > FILE.")
        if is_feed_import_running():
            raise CommandError("A supplier import is running; try again once it ended.")
        with TemporaryDirectory() as name:
            folder = Path(name)
            counts = self._dump(folder=folder)
            archive = folder / "content.tar"
            with tarfile.open(archive, "w") as tar:
                for file in (
                    MANIFEST_FILE,
                    DUMP_FILE,
                    MOVEMENTS_FILE,
                    VOUCHERS_FILE,
                    REVIEWS_FILE,
                ):
                    tar.add(folder / file, arcname=file)
            size = archive.stat().st_size
            sys.stdout.buffer.write(f"{size}\n".encode())
            with archive.open("rb") as source:
                shutil.copyfileobj(source, sys.stdout.buffer)
            sys.stdout.buffer.flush()
        logger.info(
            "Content dumped: %s products, %s supplier items, %s stock movements, "
            "%s vouchers, %s reviews, %s bytes",
            counts["catalog_product"],
            counts["suppliers_supplieritem"],
            counts["suppliers_stockmovement"],
            counts["discounts_voucher"],
            counts["reviews_review"],
            size,
        )

    def _dump(self, *, folder: Path) -> dict[str, int]:
        """Write every file of the archive to folder, all read in one snapshot.

        Returns:
            The number of rows written per table.
        """
        tables = get_content_tables()
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute("SELECT pg_export_snapshot()")
            snapshot = cursor.fetchone()[0]
            empty = sorted(
                set(connection.introspection.table_names(cursor)) - set(tables)
            )
            run_pg_dump(snapshot=snapshot, empty=empty, target=folder / DUMP_FILE)
            counts = {}
            for table in tables:
                cursor.execute(
                    f"SELECT count(*) FROM {connection.ops.quote_name(table)}"
                )
                counts[table] = cursor.fetchone()[0]
            for file, (model, query) in get_filtered_rows().items():
                counts[model._meta.db_table] = copy_rows(
                    query=query, target=folder / file
                )
            cursor.execute("SELECT app, name FROM django_migrations ORDER BY id")
            migrations = cursor.fetchall()
        manifest = {
            "made_at": timezone.now().isoformat(),
            "migrations": migrations,
            "counts": counts,
            "empty": [table for table in empty if table not in counts],
        }
        (folder / MANIFEST_FILE).write_text(json.dumps(manifest))
        return counts


def get_filtered_rows() -> dict[str, tuple[type[models.Model], str]]:
    """Return the query behind each file that holds part of a table, with its model.

    Stock movements leave out those of orders and the account behind a manual one,
    vouchers those made for one address, and reviews the buyer's name and order.
    Each file names its columns, so a column added to one of these tables stays
    out until it is listed here.
    """
    movement = _columns(StockMovement, MOVEMENT_FIELDS)
    voucher = _columns(Voucher, VOUCHER_FIELDS)
    return {
        MOVEMENTS_FILE: (
            StockMovement,
            (
                f"SELECT {movement} FROM {_table(StockMovement)} "
                f"WHERE reason IN ('{Reason.IMPORT}', '{Reason.MANUAL}') ORDER BY id"
            ),
        ),
        VOUCHERS_FILE: (
            Voucher,
            f"SELECT {voucher} FROM {_table(Voucher)} WHERE email = '' ORDER BY id",
        ),
        REVIEWS_FILE: (
            Review,
            (
                "SELECT review.product_id, review.rating, review.title, review.body, "
                "review.published_at, line.product_name, line.variant_name, line.sku "
                f"FROM {_table(Review)} review "
                f"JOIN {_table(OrderLine)} line ON line.id = review.order_line_id "
                f"WHERE review.status = '{Review.Status.PUBLISHED}' ORDER BY review.id"
            ),
        ),
    }


def copy_rows(*, query: str, target: Path) -> int:
    """Write the rows of query to target as CSV with a header; return their number."""
    with connection.cursor() as cursor, target.open("wb") as file:
        with cursor.copy(f"COPY ({query}) TO STDOUT (FORMAT csv, HEADER)") as rows:
            for chunk in rows:
                file.write(chunk)
        return cursor.rowcount


def run_pg_dump(*, snapshot: str, empty: list[str], target: Path) -> None:
    """Write the database to target, with no rows for the tables in empty.

    Args:
        snapshot: Exported snapshot of an open transaction to read in.
        empty: Tables that keep their structure only.
        target: File to write, in PostgreSQL's custom format.

    Raises:
        CommandError: when pg_dump is missing or fails.
    """
    database = settings.DATABASES["default"]
    command = [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--no-privileges",
        "--no-statistics",
        f"--snapshot={snapshot}",
        f"--file={target}",
        *(f'--exclude-table-data=public."{table}"' for table in empty),
        connection.settings_dict["NAME"],
    ]
    environment = {
        "PGHOST": database["HOST"],
        "PGPORT": database["PORT"],
        "PGUSER": database["USER"],
        "PGPASSWORD": database["PASSWORD"],
    }
    try:
        subprocess.run(
            command,
            env=os.environ
            | {key: value for key, value in environment.items() if value},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
        )
    except FileNotFoundError as exc:
        raise CommandError("pg_dump is not installed here.") from exc
    except subprocess.CalledProcessError as exc:
        raise CommandError(f"pg_dump failed: {exc.stderr.strip()}") from exc


def _columns(model: type[models.Model], fields: tuple[str, ...]) -> str:
    """Return the columns of the model's named fields for a SELECT."""
    return ", ".join(
        connection.ops.quote_name(str(model._meta.get_field(name).column))
        for name in fields
    )


def _table(model: type[models.Model]) -> str:
    """Return the model's table name, quoted."""
    return connection.ops.quote_name(model._meta.db_table)
