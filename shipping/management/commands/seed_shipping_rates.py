from decimal import ROUND_CEILING, Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from catalog.models import ProductVariant
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier
from suppliers.services import PARCEL_MAX_WEIGHT_GRAMS

SUPPLIER = "Baakman"
METHOD = "DHL parcel"
CARRIER = "DHL"
MAX_ITEMS_PER_PACKAGE = 3
MAX_PACKAGES = 3
LIGHT_MAX_WEIGHT_GRAMS = 20_000
PRICE_MULTIPLIER = Decimal("1.21")
WHOLE = Decimal(1)

RATES = [
    ("NL", "12.50", "22.00", 1, 2),
    ("BE", "16.00", "26.00", 2, 2),
    ("LU", "19.00", "29.00", 2, 3),
    ("FR", "26.00", "35.50", 3, 3),
    ("IT", "29.50", "35.00", 3, 5),
    ("SE", "33.00", "39.00", 3, 3),
    ("BG", "33.00", "37.50", 4, 7),
    ("DK", "34.50", "44.00", 3, 3),
    ("DE", "13.50", "23.50", 2, 3),
    ("EE", "29.50", "34.00", 4, 6),
    ("FI", "46.00", "50.50", 4, 4),
    ("GR", "35.00", "40.00", 3, 6),
    ("IE", "27.50", "37.50", 3, 3),
    ("HR", "45.00", "49.50", 5, 8),
    ("LV", "29.50", "34.00", 4, 6),
    ("LT", "29.50", "34.00", 4, 6),
    ("AT", "20.00", "30.00", 2, 3),
    ("PL", "20.50", "32.50", 2, 5),
    ("PT", "32.00", "36.50", 3, 5),
    ("RO", "17.00", "27.00", 3, 7),
    ("SI", "21.50", "31.50", 3, 5),
    ("SK", "17.50", "27.50", 3, 5),
    ("ES", "30.00", "35.50", 3, 5),
    ("CZ", "20.00", "30.00", 2, 5),
    ("HU", "19.50", "29.50", 3, 5),
]


class Command(BaseCommand):
    help = (
        "Create the supplier's parcel method with its rate per country and weight "
        "band, from the supplier's price list of 1 January 2026, and mark pieces "
        "too heavy for a parcel as freight-only. Rows that already exist are left "
        "as they are, so prices changed in the admin survive."
    )

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        supplier = Supplier.objects.filter(name=SUPPLIER).first()
        if supplier is None:
            raise CommandError(f"Create the supplier {SUPPLIER} first.")
        method, _ = ShippingMethod.objects.get_or_create(
            supplier=supplier,
            name=METHOD,
            defaults={
                "carrier": CARRIER,
                "max_items_per_package": MAX_ITEMS_PER_PACKAGE,
                "max_packages": MAX_PACKAGES,
            },
        )
        created = self._seed_rates(method=method)
        flagged = ProductVariant.objects.filter(
            weight_grams__gt=PARCEL_MAX_WEIGHT_GRAMS, is_freight_only=False
        ).update(is_freight_only=True, last_updated_at=timezone.now())
        self.stdout.write(
            self.style.SUCCESS(
                f"Rates created: {created}. Pieces marked freight-only: {flagged}."
            )
        )

    def _seed_rates(self, *, method: ShippingMethod) -> int:
        """Create the two weight bands of every country; return how many were new."""
        created = 0
        for country, light, heavy, min_days, max_days in RATES:
            bands = (
                (0, LIGHT_MAX_WEIGHT_GRAMS, Decimal(light)),
                (LIGHT_MAX_WEIGHT_GRAMS, PARCEL_MAX_WEIGHT_GRAMS, Decimal(heavy)),
            )
            for min_weight, max_weight, cost_price in bands:
                _, is_new = ShippingRate.objects.get_or_create(
                    method=method,
                    country=country,
                    min_weight_grams=min_weight,
                    defaults={
                        "max_weight_grams": max_weight,
                        "cost_price": cost_price,
                        "price": _customer_price(cost_price=cost_price),
                        "min_delivery_days": min_days,
                        "max_delivery_days": max_days,
                    },
                )
                created += is_new
        return created


def _customer_price(*, cost_price: Decimal) -> Decimal:
    """Return the supplier's VAT-exclusive cost plus 21%, rounded up to a whole euro."""
    return (cost_price * PRICE_MULTIPLIER).quantize(WHOLE, rounding=ROUND_CEILING)
