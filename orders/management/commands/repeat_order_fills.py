from importlib import import_module
from typing import Any

from django.apps import apps
from django.core.management.base import BaseCommand
from django.db import transaction

FILLS = (
    ("orders.migrations.0005_fill_cancel_reason_and_cart_restored_at", "fill"),
    ("orders.migrations.0006_lowercase_order_emails", "lowercase"),
    ("mailer.migrations.0007_lowercase_recipients", "lowercase"),
)


class Command(BaseCommand):
    """Repeat the data migrations for rows the previous version wrote after them.

    A deploy migrates before it restarts, so until then the previous version still
    writes orders and emails without the new values. Safe to run more than once.
    """

    help = "Fill the order and email columns the previous version left out."

    def handle(self, *args: Any, **options: Any) -> None:
        with transaction.atomic():
            for module, name in FILLS:
                getattr(import_module(module), name)(apps, None)
        self.stdout.write(self.style.SUCCESS("Orders and emails are up to date."))
