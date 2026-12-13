from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from django.db.models import Max, Min
from django.utils import timezone

from common.countries import COUNTRIES
from common.money import ZERO
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier
from suppliers.selectors import AllocationItem, AllocationPlan


class DeliveryProblem(StrEnum):
    """Why a supplier's items cannot go to a country by parcel, worst first.

    FREIGHT: a piece is freight-only or heavier than a parcel may be.
    NO_RATE: the supplier has no rate for the country.
    TOO_MANY: the pieces need more parcels than one shipment may hold.
    """

    FREIGHT = "freight"
    NO_RATE = "no_rate"
    TOO_MANY = "too_many"


WORST_FIRST = list(DeliveryProblem)
HANDLING_DAYS = (3, 5)
WEEKEND = (5, 6)


@dataclass(frozen=True, slots=True)
class ShippingOption:
    """One method's offer to deliver a supplier's items to a country.

    price is what the customer pays, with free-delivery products left out;
    cost_price is what the supplier charges for every parcel. package_count is
    the number of parcels: up to max_items_per_package pieces pay the country's
    rate once, the next ones a second time, and so on.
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

    option is None when no method of the supplier can deliver them; problem then
    says why.
    """

    supplier: Supplier
    items: list[AllocationItem]
    option: ShippingOption | None
    problem: DeliveryProblem | None = None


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
    def problem(self) -> DeliveryProblem | None:
        """The worst reason a shipment cannot be delivered; None when all can."""
        problems = [s.problem for s in self.shipments if s.problem is not None]
        return min(problems, key=WORST_FIRST.index, default=None)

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
class DeliveryEstimate:
    """What delivery to a country costs and between which days it arrives.

    The days count HANDLING_DAYS of packing and the carrier's transit, in working
    days from today.
    """

    country: str
    name: str
    price: Decimal
    earliest: date
    latest: date


@dataclass(frozen=True, slots=True)
class DeliveryDestination:
    """A country we deliver to: its delivery days and lowest price across all rates."""

    country: str
    name: str
    min_delivery_days: int
    max_delivery_days: int
    price: Decimal


def list_rate_weight_limits() -> list[int]:
    """Return the distinct weight limits of the rates on active methods, smallest first.

    The rates that carry a parcel change only at these limits, so parcels whose
    weights fall under the same smallest limit share their destinations.
    """
    return sorted(
        set(
            ShippingRate.objects.filter(method__is_active=True).values_list(
                "max_weight_grams", flat=True
            )
        )
    )


def list_delivery_destinations(
    *, weight_grams: int | None = None
) -> list[DeliveryDestination]:
    """List the countries that have a rate on an active method, in one query.

    Args:
        weight_grams: Count only the rates whose weight band carries a parcel
            this heavy, so each price is what one such parcel costs.

    Returns:
        One DeliveryDestination per country, ordered by country name, with the
        fewest and the most delivery days of its rates and their lowest price.
    """
    rates = ShippingRate.objects.filter(method__is_active=True)
    if weight_grams is not None:
        rates = rates.filter(max_weight_grams__gte=weight_grams)
    rows = (
        rates.values("country")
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


def estimate_delivery(
    *,
    country: str,
    price: Decimal,
    min_delivery_days: int,
    max_delivery_days: int,
    today: date | None = None,
) -> DeliveryEstimate:
    """Date a delivery: packing in HANDLING_DAYS, then the carrier's transit.

    Weekends are skipped; public holidays are not known, so the dates are an
    estimate.

    Args:
        country: Two-letter code of the destination country.
        price: What the delivery costs the customer.
        min_delivery_days: Fewest working days the carrier takes.
        max_delivery_days: Most working days the carrier takes.
        today: Day to count from; the store's today when None.
    """
    start = today or timezone.localdate()
    return DeliveryEstimate(
        country=country,
        name=COUNTRIES.get(country, country),
        price=price,
        earliest=_add_working_days(start, HANDLING_DAYS[0] + min_delivery_days),
        latest=_add_working_days(start, HANDLING_DAYS[1] + max_delivery_days),
    )


def estimate_shipping(*, quote: ShippingQuote) -> DeliveryEstimate | None:
    """Date and price a shipping quote with estimate_delivery.

    Args:
        quote: Quote from get_shipping_quote.

    Returns:
        The estimate, or None when the quote has nothing to ship or a shipment
        cannot be delivered.
    """
    if not quote.shipments or not quote.is_deliverable:
        return None
    return estimate_delivery(
        country=quote.country,
        price=quote.price,
        min_delivery_days=quote.min_delivery_days or 0,
        max_delivery_days=quote.max_delivery_days or 0,
    )


def _add_working_days(start: date, days: int) -> date:
    """Return the day that many working days after start."""
    day = start
    while days > 0:
        day += timedelta(days=1)
        if day.weekday() not in WEEKEND:
            days -= 1
    return day


def get_shipping_quote(*, plan: AllocationPlan, country: str) -> ShippingQuote:
    """Price the delivery of an allocation plan to a country in one query.

    Args:
        plan: Stock picks to deliver; their variants need product loaded.
        country: Two-letter code of the destination country.

    Returns:
        A ShippingQuote with one shipment per supplier, each on its cheapest
        active method. A parcel holds at most max_items_per_package pieces and
        weighs at most the country's heaviest band; each parcel pays the rate of
        its own weight band. A method is not offered for a freight-only or
        overweight piece, or for more parcels than max_packages, and the
        shipment then carries the problem. Units of products with free shipping
        count for cost_price and package_count but not for price.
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
        _quote_shipment(supplier=supplier, items=items, methods=methods[supplier.pk])
        for supplier, items in groups.items()
    ]
    return ShippingQuote(
        country=country,
        shipments=shipments,
        price=sum((s.option.price for s in shipments if s.option), ZERO),
    )


def _quote_shipment(
    *,
    supplier: Supplier,
    items: list[AllocationItem],
    methods: dict[ShippingMethod, list[ShippingRate]],
) -> ShipmentQuote:
    """Quote the items on the supplier's cheapest method, or say why none ships."""
    offers = [
        _offer(method=method, rates=rates, items=items)
        for method, rates in methods.items()
    ]
    options = [offer for offer in offers if isinstance(offer, ShippingOption)]
    if options:
        cheapest = min(
            options,
            key=lambda option: (option.price, option.cost_price, option.method.pk),
        )
        return ShipmentQuote(supplier=supplier, items=items, option=cheapest)
    problem = min(
        (offer for offer in offers if isinstance(offer, DeliveryProblem)),
        key=WORST_FIRST.index,
        default=DeliveryProblem.NO_RATE,
    )
    return ShipmentQuote(supplier=supplier, items=items, option=None, problem=problem)


def _offer(
    *, method: ShippingMethod, rates: list[ShippingRate], items: list[AllocationItem]
) -> ShippingOption | DeliveryProblem:
    """Price the items on one method, or name what keeps it from carrying them.

    rates are one country's bands, lightest first.
    """
    max_weight = rates[-1].max_weight_grams
    if any(
        item.variant.is_freight_only or (item.variant.weight_grams or 0) > max_weight
        for item in items
    ):
        return DeliveryProblem.FREIGHT
    if (
        sum(item.quantity for item in items)
        > method.max_items_per_package * method.max_packages
    ):
        return DeliveryProblem.TOO_MANY
    parcels = _parcel_rates(method=method, rates=rates, items=items)
    if len(parcels) > method.max_packages:
        return DeliveryProblem.TOO_MANY
    charged = _parcel_rates(
        method=method,
        rates=rates,
        items=[item for item in items if not item.variant.product.has_free_shipping],
    )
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
) -> list[ShippingRate]:
    """Pack the items' units into parcels and return the rate each parcel pays.

    rates are one country's bands, lightest first, and no unit is heavier than
    the heaviest band.
    """
    parcels = _pack_parcels(
        weights=[
            item.variant.weight_grams or 0
            for item in items
            for _ in range(item.quantity)
        ],
        max_items=method.max_items_per_package,
        max_weight=rates[-1].max_weight_grams,
    )
    return [
        next(rate for rate in rates if weight <= rate.max_weight_grams)
        for weight in parcels
    ]


def _pack_parcels(*, weights: list[int], max_items: int, max_weight: int) -> list[int]:
    """Pack unit weights into parcels and return the weight of each parcel.

    The heaviest unit goes first, each into the first parcel that holds fewer
    than max_items units and stays within max_weight with it; a unit that fits
    none opens a new parcel. So three light pieces share one parcel, a fourth
    opens a second, and two pieces too heavy to travel together get one each.
    """
    parcels: list[list[int]] = []
    for weight in sorted(weights, reverse=True):
        parcel = next(
            (
                parcel
                for parcel in parcels
                if len(parcel) < max_items and sum(parcel) + weight <= max_weight
            ),
            None,
        )
        if parcel is None:
            parcels.append([weight])
        else:
            parcel.append(weight)
    return [sum(parcel) for parcel in parcels]
