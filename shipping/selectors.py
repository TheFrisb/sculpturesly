from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from functools import cache
from typing import Any

from django.db.models import Max, Min, QuerySet, Subquery
from django.utils import timezone
from holidays import country_holidays

from catalog.models import ProductVariant
from common.countries import EU_COUNTRIES, country_name
from common.money import ZERO
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier
from suppliers.selectors import AllocationItem, AllocationPlan


class DeliveryProblem(StrEnum):
    """Why a supplier's items cannot be delivered to a country, declared worst first.

    FREIGHT: an item is freight-only or exceeds the parcel weight limit.
    NO_RATE: the supplier has no rate for the country.
    TOO_MANY: the items need more parcels than a shipment allows.
    """

    FREIGHT = "freight"
    NO_RATE = "no_rate"
    TOO_MANY = "too_many"


WORST_FIRST = list(DeliveryProblem)
HANDLING_DAYS = (1, 2)
HANDLING_COUNTRY = "NL"
WEEKEND = (5, 6)
LEAST_SPARE_GRAMS = 1000


@dataclass(frozen=True, slots=True)
class ParcelUse:
    """How the items of a delivery fill its parcels.

    price_each is what every parcel pays, None when they differ. spare_pieces and
    spare_grams are what a single parcel still takes for the price it pays, both 0 when
    it takes nothing worth telling. next_price is the least that one more piece adds
    once a single parcel holds its number of pieces, None before that. is_full tells
    that the delivery holds as many pieces as one may.
    """

    count: int
    price_each: Decimal | None = None
    spare_pieces: int = 0
    spare_grams: int = 0
    next_price: Decimal | None = None
    is_full: bool = False


@dataclass(frozen=True, slots=True)
class ShippingOption:
    """One method's price and delivery days for a supplier's items.

    method is None for a delivery that was agreed on in a quote.

    price is charged to the customer and excludes products with free shipping;
    cost_price is the supplier's charge for every parcel. Each of the package_count
    parcels pays the rate of its own weight band. parcels is None when an item has free
    shipping and for a delivery that was agreed on.
    """

    method: ShippingMethod | None
    price: Decimal
    cost_price: Decimal
    package_count: int
    min_delivery_days: int
    max_delivery_days: int
    parcels: ParcelUse | None = None


@dataclass(frozen=True, slots=True)
class AgreedDelivery:
    """What the store agreed on with a buyer for delivering one cart.

    The days are the carrier's transit, as those of a rate are.
    """

    price: Decimal
    cost_price: Decimal
    min_delivery_days: int
    max_delivery_days: int


@dataclass(frozen=True, slots=True)
class ShipmentQuote:
    """One supplier's items and the cheapest option to deliver them.

    option is None when no method can deliver them; problem then holds the reason.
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
        """The worst problem among the shipments; None when all are deliverable."""
        problems = [s.problem for s in self.shipments if s.problem is not None]
        return min(problems, key=WORST_FIRST.index, default=None)

    @property
    def parcels(self) -> ParcelUse | None:
        """How the parcels are filled; None unless one supplier sends everything."""
        if len(self.shipments) != 1 or self.shipments[0].option is None:
            return None
        return self.shipments[0].option.parcels

    @property
    def min_delivery_days(self) -> int | None:
        """Highest minimum delivery days among the shipments; None if none ship."""
        return max(
            (s.option.min_delivery_days for s in self.shipments if s.option),
            default=None,
        )

    @property
    def max_delivery_days(self) -> int | None:
        """Highest maximum delivery days among the shipments; None if none ship."""
        return max(
            (s.option.max_delivery_days for s in self.shipments if s.option),
            default=None,
        )


@dataclass(frozen=True, slots=True)
class DeliveryEstimate:
    """Price and arrival window of a delivery to a country.

    The window covers HANDLING_DAYS plus the carrier's transit, in working days.
    """

    country: str
    name: str
    price: Decimal
    earliest: date
    latest: date


@dataclass(frozen=True, slots=True)
class DeliveryDestination:
    """A delivery country with the day range and lowest price across its rates."""

    country: str
    name: str
    min_delivery_days: int
    max_delivery_days: int
    price: Decimal


@dataclass(frozen=True, slots=True)
class RateTable:
    """The countries with a rate: for any weight, and for each weight limit in grams.

    by_limit holds the limits in ascending order. A country stands under a limit when a
    rate of it goes at least that far.
    """

    destinations: list[DeliveryDestination]
    by_limit: dict[int, list[DeliveryDestination]]


@dataclass(frozen=True, slots=True)
class DeliveryChoices:
    """The countries a buyer can pick, before the weight of the delivery is known.

    asked maps the EU countries without any rate to their names: a delivery price can
    be asked for there. lowest is the lowest price of a parcel, None without a rate.
    """

    priced: list[DeliveryDestination]
    asked: dict[str, str]
    lowest: Decimal | None


def list_rate_weight_limits() -> list[int]:
    """Return the distinct weight limits of active methods' rates in grams, ascending.

    Parcels whose weights share the same smallest limit have the same destinations.
    """
    return sorted(
        set(
            ShippingRate.objects.filter(method__is_active=True).values_list(
                "max_weight_grams", flat=True
            )
        )
    )


def list_parcel_variants() -> QuerySet[ProductVariant]:
    """Return the variants that are sent as a parcel, so the checkout can price them.

    Their weight is on file and at most the highest limit of an active method's rates.
    """
    limits = (
        ShippingRate.objects.filter(method__is_active=True)
        .order_by("-max_weight_grams")
        .values("max_weight_grams")
    )
    return ProductVariant.objects.filter(
        is_freight_only=False, weight_grams__lte=Subquery(limits[:1])
    )


def list_delivery_destinations(
    *, weight_grams: int | None = None
) -> list[DeliveryDestination]:
    """Return the countries that have a rate on an active method, in one query.

    Args:
        weight_grams: Include only rates whose weight limit covers a parcel of this
            weight, so each price is that of one such parcel.

    Returns:
        One DeliveryDestination per country, ordered by country name.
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
            name=country_name(row["country"]),
            min_delivery_days=row["min_days"],
            max_delivery_days=row["max_days"],
            price=row["lowest_price"],
        )
        for row in rows
    ]
    return sorted(destinations, key=lambda destination: destination.name)


def read_rate_table() -> RateTable:
    """Return list_delivery_destinations without a weight and for every limit.

    In one query, for a page that shows several weights.
    """
    rows = list(
        ShippingRate.objects.filter(method__is_active=True)
        .values("country", "max_weight_grams")
        .annotate(
            min_days=Min("min_delivery_days"),
            max_days=Max("max_delivery_days"),
            lowest_price=Min("price"),
        )
        .order_by("country")
    )
    limits = sorted({row["max_weight_grams"] for row in rows})
    return RateTable(
        destinations=_merge_rates(rows),
        by_limit={
            limit: _merge_rates(
                [row for row in rows if row["max_weight_grams"] >= limit]
            )
            for limit in limits
        },
    )


def _merge_rates(rows: Iterable[Mapping[str, Any]]) -> list[DeliveryDestination]:
    """Return a destination per country from its rates, ordered by country name."""
    countries = defaultdict(list)
    for row in rows:
        countries[row["country"]].append(row)
    destinations = [
        DeliveryDestination(
            country=country,
            name=country_name(country),
            min_delivery_days=min(row["min_days"] for row in rates),
            max_delivery_days=max(row["max_days"] for row in rates),
            price=min(row["lowest_price"] for row in rates),
        )
        for country, rates in countries.items()
    ]
    return sorted(destinations, key=lambda destination: destination.name)


def get_delivery_choices(
    *, priced: list[DeliveryDestination] | None = None
) -> DeliveryChoices:
    """Return every country to choose from, in one query.

    Args:
        priced: The answer of list_delivery_destinations without a weight; None to read
            it here.
    """
    if priced is None:
        priced = list_delivery_destinations()
    known = {place.country for place in priced}
    return DeliveryChoices(
        priced=priced,
        asked={code: name for code, name in EU_COUNTRIES.items() if code not in known},
        lowest=min((place.price for place in priced), default=None),
    )


def estimate_delivery(
    *,
    country: str,
    price: Decimal,
    min_delivery_days: int,
    max_delivery_days: int,
    today: date | None = None,
) -> DeliveryEstimate:
    """Calculate the arrival window: HANDLING_DAYS, then the carrier's transit.

    The transit follows the working days of the destination, so a parcel never arrives
    on a public holiday there.

    Args:
        country: Two-letter code of the destination country.
        price: Delivery price charged to the customer.
        min_delivery_days: Minimum transit in working days.
        max_delivery_days: Maximum transit in working days.
        today: Start date; defaults to the current local date.
    """
    first, last = get_dispatch_window(today=today or timezone.localdate())
    return DeliveryEstimate(
        country=country,
        name=country_name(country),
        price=price,
        earliest=add_working_days(first, min_delivery_days, country=country),
        latest=add_working_days(last, max_delivery_days, country=country),
    )


def estimate_shipping(*, quote: ShippingQuote) -> DeliveryEstimate | None:
    """Return the price and arrival window of a shipping quote.

    Returns:
        The estimate, or None when the quote has no shipments or one of them cannot
        be delivered.
    """
    if not quote.shipments or not quote.is_deliverable:
        return None
    return estimate_delivery(
        country=quote.country,
        price=quote.price,
        min_delivery_days=quote.min_delivery_days or 0,
        max_delivery_days=quote.max_delivery_days or 0,
    )


def get_dispatch_window(*, today: date) -> tuple[date, date]:
    """Return the first and last day a parcel paid for today leaves the supplier.

    That is HANDLING_DAYS later, in the working days of HANDLING_COUNTRY.
    """
    fewest, most = HANDLING_DAYS
    return (
        add_working_days(today, fewest, country=HANDLING_COUNTRY),
        add_working_days(today, most, country=HANDLING_COUNTRY),
    )


def add_working_days(start: date, days: int, *, country: str) -> date:
    """Return the date a number of working days after start.

    Weekends and the country's national public holidays do not count, and the date
    returned is never one of them, not even for 0 days.

    Args:
        country: Two-letter code of the country whose public holidays apply.
    """
    day = start
    while days > 0 or not _is_working_day(day, country=country):
        day += timedelta(days=1)
        if _is_working_day(day, country=country):
            days -= 1
    return day


def get_shipping_quote(*, plan: AllocationPlan, country: str) -> ShippingQuote:
    """Price the delivery of an allocation plan to a country in one query.

    A parcel holds at most max_items_per_package units and weighs at most the country's
    heaviest band; each parcel pays the rate of its own weight band. A method is
    excluded for a freight-only or overweight item, or above max_packages parcels.

    Args:
        plan: Stock picks to deliver; their variants need product loaded.
        country: Two-letter code of the destination country.

    Returns:
        One shipment per supplier, each on its cheapest active method or with the
        problem that prevents delivery. Products with free shipping count toward
        cost_price and package_count but not price.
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


def get_agreed_quote(
    *, plan: AllocationPlan, country: str, delivery: AgreedDelivery
) -> ShippingQuote:
    """Return the delivery of an allocation plan on the terms agreed with the buyer.

    One price covers the whole delivery, so the first supplier's shipment carries it
    and any other costs nothing.
    """
    shipments = [
        ShipmentQuote(
            supplier=supplier,
            items=items,
            option=ShippingOption(
                method=None,
                price=ZERO if position else delivery.price,
                cost_price=ZERO if position else delivery.cost_price,
                package_count=1,
                min_delivery_days=delivery.min_delivery_days,
                max_delivery_days=delivery.max_delivery_days,
            ),
        )
        for position, (supplier, items) in enumerate(plan.by_supplier().items())
    ]
    return ShippingQuote(country=country, shipments=shipments, price=delivery.price)


def needs_delivery_quote(*, variant: ProductVariant) -> bool:
    """Return whether the checkout has no delivery price for a variant anywhere.

    It is too heavy for a parcel, or its weight is not on file.

    Args:
        variant: Load product__product_type to save two queries.
    """
    return variant.is_freight_only and variant.product.product_type.is_shipping_required


def _is_working_day(day: date, *, country: str) -> bool:
    """Return whether a day is neither a weekend day nor a public holiday."""
    return day.weekday() not in WEEKEND and day not in _list_public_holidays(
        country=country, year=day.year
    )


@cache
def _list_public_holidays(*, country: str, year: int) -> frozenset[date]:
    """Return the public holidays of a year that apply in the whole country."""
    return frozenset(country_holidays(country, years=year))


def _quote_shipment(
    *,
    supplier: Supplier,
    items: list[AllocationItem],
    methods: dict[ShippingMethod, list[ShippingRate]],
) -> ShipmentQuote:
    """Quote the items on the supplier's cheapest method, or with the worst problem."""
    offers = [
        _offer(method=method, rates=rates, items=items)
        for method, rates in methods.items()
    ]
    options = [offer for offer in offers if isinstance(offer, ShippingOption)]
    if options:
        cheapest = min(
            options,
            key=lambda option: (
                option.price,
                option.cost_price,
                option.method.pk if option.method else 0,
            ),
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
    """Price the items on one method, or return the problem that excludes it.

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
        parcels=(
            _parcel_use(method=method, rates=rates, items=items, parcels=parcels)
            if len(charged) == len(parcels)
            and not any(item.variant.product.has_free_shipping for item in items)
            else None
        ),
    )


def _parcel_use(
    *,
    method: ShippingMethod,
    rates: list[ShippingRate],
    items: list[AllocationItem],
    parcels: list[ShippingRate],
) -> ParcelUse:
    """Describe how full the parcels are.

    rates are one country's bands, lightest first, and parcels the band of each parcel.
    The spare room is told for a single parcel only: with several, one more piece can
    move the others between them and change what they pay.
    """
    prices = {rate.price for rate in parcels}
    price_each = prices.pop() if len(prices) == 1 else None
    pieces = sum(item.quantity for item in items)
    if len(parcels) > 1:
        return ParcelUse(
            count=len(parcels),
            price_each=price_each,
            is_full=pieces == method.max_items_per_package * method.max_packages,
        )
    spare_pieces = method.max_items_per_package - pieces
    spare_grams = parcels[0].max_weight_grams - sum(
        (item.variant.weight_grams or 0) * item.quantity for item in items
    )
    has_room = spare_pieces > 0 and spare_grams >= LEAST_SPARE_GRAMS
    return ParcelUse(
        count=1,
        price_each=price_each,
        spare_pieces=spare_pieces if has_room else 0,
        spare_grams=spare_grams if has_room else 0,
        next_price=(
            rates[0].price if spare_pieces == 0 and method.max_packages > 1 else None
        ),
        is_full=spare_pieces == 0 and method.max_packages == 1,
    )


def _parcel_rates(
    *, method: ShippingMethod, rates: list[ShippingRate], items: list[AllocationItem]
) -> list[ShippingRate]:
    """Pack the items into parcels and return the rate of each parcel.

    rates are one country's bands, lightest first; no unit may exceed the heaviest.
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
    """Pack units into parcels by first-fit decreasing and return the parcel weights.

    A parcel holds at most max_items units and max_weight grams. A single unit heavier
    than max_weight still gets its own parcel, so callers must exclude it.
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
