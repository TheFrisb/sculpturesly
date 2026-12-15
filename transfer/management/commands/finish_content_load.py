import csv
import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.core.management.color import no_style
from django.db import connection, models, transaction
from django.utils import timezone

from accounts.models import User
from discounts.models import Voucher
from orders.models import Order, OrderLine
from reviews.models import Review
from suppliers.models import StockMovement
from transfer.pull import MOVEMENTS_FILE, ORIGINALS_FILE, REVIEWS_FILE, VOUCHERS_FILE
from transfer.services import settle_pulled_content

ADMIN = "admin"
STAND_IN_EMAIL = "reviews@example.invalid"
REVIEWERS = (
    "Anna B.",
    "Thomas K.",
    "Sofie L.",
    "Marc D.",
    "Elena R.",
    "Jonas W.",
    "Claire M.",
    "Pieter V.",
)


class Command(BaseCommand):
    help = (
        "Complete a database that pull_content just restored: load the rows that "
        "came beside the dump, migrate, and add a local admin account. Run by "
        "pull_content only."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("folder", type=Path, help="The unpacked dump.")

    def handle(self, *args: Any, **options: Any) -> None:
        name = connection.settings_dict["NAME"]
        if not settings.DEBUG or not name.endswith("_incoming"):
            raise CommandError("This runs on a database that is being pulled only.")
        folder: Path = options["folder"]
        with transaction.atomic():
            movements = load_rows(model=StockMovement, source=folder / MOVEMENTS_FILE)
            vouchers = load_rows(model=Voucher, source=folder / VOUCHERS_FILE)
        self.stdout.write(f"Loaded {movements} stock changes and {vouchers} vouchers.")
        call_command("migrate", interactive=False, stdout=self.stdout)
        with transaction.atomic(), connection.cursor() as cursor:
            for statement in connection.ops.sequence_reset_sql(
                no_style(), [StockMovement, Voucher]
            ):
                cursor.execute(statement)
            reviews = load_reviews(source=folder / REVIEWS_FILE)
            settle_pulled_content(
                originals=json.loads((folder / ORIGINALS_FILE).read_text())
            )
            User.objects.create_superuser(
                ADMIN,
                f"{ADMIN}@example.com",
                ADMIN,
                email_verified_at=timezone.now(),
            )
        self.stdout.write(
            f"Loaded {reviews} reviews, released the stock held by orders, marked the "
            f"supplier items as in step and made the account {ADMIN}."
        )


def load_rows(*, model: type[models.Model], source: Path) -> int:
    """Load a CSV file into the model's table, into the columns its header names.

    Args:
        model: Model whose table the rows came from.
        source: File written by copy_rows.

    Returns:
        The number of rows.
    """
    with source.open("rb") as file, connection.cursor() as cursor:
        header = next(csv.reader([file.readline().decode()]))
        columns = ", ".join(connection.ops.quote_name(column) for column in header)
        table = connection.ops.quote_name(model._meta.db_table)
        with cursor.copy(f"COPY {table} ({columns}) FROM STDIN (FORMAT csv)") as rows:
            while chunk := file.read(64 * 1024):
                rows.write(chunk)
        return cursor.rowcount


def load_reviews(*, source: Path) -> int:
    """Create the reviews of a CSV file under made-up names.

    A review belongs to a piece someone ordered, so all of them hang on one
    canceled order without an address, a payment or a parcel.

    Args:
        source: File with the columns that dump_content gives a review.

    Returns:
        The number of reviews.
    """
    with source.open(newline="") as file:
        rows = list(csv.DictReader(file))
    if not rows:
        return 0
    order = Order.objects.create(
        email=STAND_IN_EMAIL,
        status=Order.Status.CANCELED,
        customer_note="Holds the reviews pulled from production.",
    )
    lines = OrderLine.objects.bulk_create(
        OrderLine(
            order=order,
            product_name=row["product_name"],
            variant_name=row["variant_name"],
            sku=row["sku"],
            quantity=1,
            unit_price=0,
        )
        for row in rows
    )
    Review.objects.bulk_create(
        Review(
            product_id=row["product_id"],
            order_line=line,
            rating=row["rating"],
            title=row["title"],
            body=row["body"],
            author_name=REVIEWERS[position % len(REVIEWERS)],
            status=Review.Status.PUBLISHED,
            published_at=row["published_at"],
        )
        for position, (row, line) in enumerate(zip(rows, lines, strict=True))
    )
    return len(rows)
