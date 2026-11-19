from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import batched

from django.db.models import Max, Min

from common.countries import COUNTRIES
from common.money import ZERO
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier
from suppliers.selectors import AllocationItem, AllocationPlan


@dataclass(frozen=True, slots=True)
class ShippingOption:
    """One method's offer to deliver a supplier's items to a country.

    price is what the customer pays, with free-delivery products left out;
    cost_price is what the supplier charges for every parcel.
    """

    method: ShippingMethod
    price: Decimal
    cost_price: Decimal
    package_count: int
    min_delivery_days: int
    max_delivery_days: int


@dataclass(frozen=True, slots=True)
class ShipmentQuote:
    """The items one supplier ships and the cheapest way to deliver them.

    option is None when no method of the supplier can deliver them.
    """

    supplier: Supplier
    items: list[AllocationItem]
    option: ShippingOption | None


@dataclass(frozen=True, slots=True)
class ShippingQuote:
    """Delivery of an allocation plan to a country: one shipment per supplier."""

    country: str
    shipments: list[ShipmentQuote] = field(default_factory=list)
    price: Decimal = ZERO

    @property
    def is_deliverable(self) -> bool:
        """Whether every shipment has a method that can deliver it."""
        return all(shipment.option is not None for shipment in self.shipments)

    @property
    def min_delivery_days(self) -> int | None:
        """Earliest day count by which every shipment arrives; None if none ship."""
        return max(
            (s.option.min_delivery_days for s in self.shipments if s.option),
            default=None,
        )

    @property
    def max_delivery_days(self) -> int | None:
        """Latest day count by which every shipment arrives; None if none ship."""
        return max(
            (s.option.max_delivery_days for s in self.shipments if s.option),
            default=None,
        )


@dataclass(frozen=True, slots=True)
class DeliveryDestination:
    """A country we deliver to: its delivery days and lowest price across all rates."""

    country: str
    name: str
    min_delivery_days: int
    max_delivery_days: int
    price: Decimal


def list_delivery_destinations() -> list[DeliveryDestination]:
    """List the countries that have a rate on an active method, in one query.

    Use on the delivery page; a cart is priced with get_shipping_quote instead.

    Returns:
        One DeliveryDestination per country, ordered by country name, with the
        fewest and the most delivery days of its rates and their lowest price.
    """
    rows = (
        ShippingRate.objects.filter(method__is_active=True)
        .values("country")
        .annotate(
            min_days=Min("min_delivery_days"),
            max_days=Max("max_delivery_days"),
            lowest_price=Min("price"),
        )
        .order_by("country")
    )
    destinations = [
        DeliveryDestination(
            country=row["country"],
            name=COUNTRIES.get(row["country"], row["country"]),
            min_delivery_days=row["min_days"],
            max_delivery_days=row["max_days"],
            price=row["lowest_price"],
        )
        for row in rows
    ]
    return sorted(destinations, key=lambda destination: destination.name)


def get_shipping_quote(*, plan: AllocationPlan, country: str) -> ShippingQuote:
    """Price the delivery of an allocation plan to a country in one query.

    Use through get_cart_totals, so the checkout page and place_order quote the
    same way; nothing is written.

    Args:
        plan: Stock picks to deliver; their variants need product loaded.
        country: Two-letter code of the destination country.

    Returns:
        A ShippingQuote with one shipment per supplier, each on its cheapest
        active method. A method packs the units heaviest first into parcels of
        max_items_per_package and prices each parcel by its weight band; it is
        not offered for a freight-only variant, for more parcels than
        max_packages, or for a parcel heavier than its bands for that country.
        Units of products with free shipping count for cost_price and
        package_count but not for price.
    """
    groups = plan.by_supplier()
    if not groups:
        return ShippingQuote(country=country)
    rates = (
        ShippingRate.objects.filter(
            country=country,
            method__is_active=True,
            method__supplier__in=list(groups),
        )
        .select_related("method")
        .order_by("method_id", "min_weight_grams")
    )
    methods = defaultdict(lambda: defaultdict(list))
    for rate in rates:
        methods[rate.method.supplier_id][rate.method].append(rate)
    shipments = [
        ShipmentQuote(
            supplier=supplier,
            items=items,
            option=_cheapest_option(items=items, methods=methods[supplier.pk]),
        )
        for supplier, items in groups.items()
    ]
    return ShippingQuote(
        country=country,
        shipments=shipments,
        price=sum((s.option.price for s in shipments if s.option), ZERO),
    )


def _cheapest_option(
    *, items: list[AllocationItem], methods: dict[ShippingMethod, list[ShippingRate]]
) -> ShippingOption | None:
    """Return the lowest-priced option among the methods, None when none can ship."""
    options = [
        _option(method=method, rates=rates, items=items)
        for method, rates in methods.items()
    ]
    return min(
        (option for option in options if option is not None),
        key=lambda option: (option.price, option.cost_price, option.method.pk),
        default=None,
    )


def _option(
    *, method: ShippingMethod, rates: list[ShippingRate], items: list[AllocationItem]
) -> ShippingOption | None:
    """Price the items on one method; None when the method cannot carry them."""
    if any(item.variant.is_freight_only for item in items):
        return None
    parcels = _parcel_rates(method=method, rates=rates, items=items)
    charged = _parcel_rates(
        method=method,
        rates=rates,
        items=[item for item in items if not item.variant.product.has_free_shipping],
    )
    if parcels is None or charged is None or len(parcels) > method.max_packages:
        return None
    return ShippingOption(
        method=method,
        price=sum((rate.price for rate in charged), ZERO),
        cost_price=sum((rate.cost_price for rate in parcels), ZERO),
        package_count=len(parcels),
        min_delivery_days=max(rate.min_delivery_days for rate in parcels),
        max_delivery_days=max(rate.max_delivery_days for rate in parcels),
    )


def _parcel_rates(
    *, method: ShippingMethod, rates: list[ShippingRate], items: list[AllocationItem]
) -> list[ShippingRate] | None:
    """Pack the items' units into parcels and return the rate of each parcel.

    rates are one country's bands, lightest first; None when a parcel is heavier
    than the heaviest band.
    """
    weights = sorted(
        (
            item.variant.weight_grams or 0
            for item in items
            for _ in range(item.quantity)
        ),
        reverse=True,
    )
    parcels = []
    for parcel in batched(weights, method.max_items_per_package, strict=False):
        weight = sum(parcel)
        rate = next((rate for rate in rates if weight <= rate.max_weight_grams), None)
        if rate is None:
            return None
        parcels.append(rate)
    return parcels
