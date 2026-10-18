from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from orders.services import cancel_stale_orders


class Command(BaseCommand):
    help = "Cancel unpaid orders older than ORDER_UNPAID_TTL_HOURS and release stock."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--hours", type=int)

    def handle(self, *args: Any, **options: Any) -> None:
        hours = options["hours"]
        count = cancel_stale_orders(
            older_than=timedelta(hours=hours) if hours is not None else None
        )
        self.stdout.write(f"Canceled {count} stale orders.")
