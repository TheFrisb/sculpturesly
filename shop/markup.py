from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.templatetags.static import static
from django.urls import reverse
from django.utils.safestring import SafeString

from catalog.models import Category, Product, ProductVariant
from catalog.selectors import ProductDetail, get_exact_names
from common.seo import SITE_NAME, absolute_url, breadcrumbs, structured_data
from common.templatetags.formats import without_article
from reviews.models import MAX_RATING
from reviews.selectors import ProductReviews
from shipping.selectors import (
    HANDLING_DAYS,
    DeliveryDestination,
    list_delivery_destinations,
)
from suppliers.selectors import is_sellable

LEGAL_NAME = "Affluent-AA"
VAT_NUMBER = "BG208099602"
ADDRESS = {
    "@type": "PostalAddress",
    "streetAddress": "Knyaz Boris 15",
    "postalCode": "2850",
    "addressLocality": "Petrich",
    "addressCountry": "BG",
}
DESCRIPTION = (
    "An online shop for sculpture and decorative objects in bronze, iron, glass and "
    "resin, run from Petrich, Bulgaria, that delivers across the European Union."
)
RETURN_DAYS = 14
RETURN_COUNTRY = "NL"
LOGO = "shop/favicon.svg"
COLOUR_SLUG = "colour"
ADULT = "https://schema.org/SexualContentConsideration"


def store_id() -> str:
    """Return the @id of the shop's OnlineStore node, the same on every page."""
    return absolute_url("/#store")


def store(*, countries: Sequence[str]) -> dict[str, Any]:
    """Return the shop as a schema.org OnlineStore: the company and its return policy.

    The email address and the phone number are left out until they are set. The company
    must match the footer and the terms.

    Args:
        countries: Codes of the countries delivered to.
    """
    contact = {"email": settings.CONTACT_EMAIL, "telephone": settings.CONTACT_PHONE}
    return {
        **seller(),
        "legalName": LEGAL_NAME,
        "description": DESCRIPTION,
        "logo": absolute_url(static(LOGO)),
        "address": ADDRESS,
        "vatID": VAT_NUMBER,
        **{key: value for key, value in contact.items() if value},
        "hasMerchantReturnPolicy": return_policy(countries=countries),
    }


def seller() -> dict[str, Any]:
    """Return the shop's OnlineStore node by name and address only."""
    return {
        "@type": "OnlineStore",
        "@id": store_id(),
        "name": SITE_NAME,
        "url": absolute_url(reverse("shop:home")),
    }


def return_policy(*, countries: Sequence[str]) -> dict[str, Any]:
    """Return the return policy as a schema.org MerchantReturnPolicy.

    Returns are accepted within RETURN_DAYS of delivery, by post to RETURN_COUNTRY at
    the customer's cost, for a full refund; a broken or faulty piece goes back free of
    charge. Must match the returns page.

    Args:
        countries: Codes of the countries delivered to.
    """
    return {
        "@type": "MerchantReturnPolicy",
        "applicableCountry": list(countries),
        "returnPolicyCountry": RETURN_COUNTRY,
        "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow",
        "merchantReturnDays": RETURN_DAYS,
        "returnMethod": "https://schema.org/ReturnByMail",
        "returnFees": "https://schema.org/ReturnFeesCustomerResponsibility",
        "itemDefectReturnFees": "https://schema.org/FreeReturn",
        "refundType": "https://schema.org/FullRefund",
        "merchantReturnLink": absolute_url(reverse("shop:returns")),
    }


def shipping_details(
    *, destinations: Sequence[DeliveryDestination], is_free: bool
) -> list[dict[str, Any]]:
    """Return a product's delivery as schema.org OfferShippingDetails.

    Countries with the same price and delivery days share one entry, because an
    entry holds one rate.

    Args:
        destinations: Rates per country, from list_delivery_destinations with the
            variant's weight.
        is_free: Whether delivery is free; every rate is then 0.
    """
    groups: dict[tuple[Decimal, int, int], list[str]] = defaultdict(list)
    for destination in destinations:
        price = Decimal(0) if is_free else destination.price
        days = (destination.min_delivery_days, destination.max_delivery_days)
        groups[price, *days].append(destination.country)
    return [
        {
            "@type": "OfferShippingDetails",
            "shippingRate": {
                "@type": "MonetaryAmount",
                "value": str(price),
                "currency": settings.STORE_CURRENCY,
            },
            "shippingDestination": [
                {"@type": "DefinedRegion", "addressCountry": country}
                for country in sorted(countries)
            ],
            "deliveryTime": {
                "@type": "ShippingDeliveryTime",
                "handlingTime": _days(*HANDLING_DAYS),
                "transitTime": _days(min_days, max_days),
            },
        }
        for (price, min_days, max_days), countries in sorted(groups.items())
    ]


def ratings(*, reviews: ProductReviews) -> dict[str, Any]:
    """Return published reviews as schema.org aggregateRating and review.

    Empty when there are no reviews.
    """
    if not reviews.count:
        return {}
    return {
        "aggregateRating": {
            "@type": "AggregateRating",
            "ratingValue": str(reviews.average),
            "reviewCount": reviews.count,
            "bestRating": MAX_RATING,
            "worstRating": 1,
        },
        "review": [
            {
                "@type": "Review",
                "reviewRating": {
                    "@type": "Rating",
                    "ratingValue": review.rating,
                    "bestRating": MAX_RATING,
                    "worstRating": 1,
                },
                "author": {"@type": "Person", "name": review.author_name},
                **(
                    {"datePublished": review.published_at.date().isoformat()}
                    if review.published_at
                    else {}
                ),
                **({"name": review.title} if review.title else {}),
                **({"reviewBody": review.body} if review.body else {}),
            }
            for review in reviews.reviews
        ],
    }


def measure(*, value: int | None, unit: str) -> dict[str, Any] | None:
    """Return a size or weight as a schema.org QuantitativeValue; None for None.

    Args:
        unit: UN/CEFACT code, e.g. MMT for millimetres or GRM for grams.
    """
    if value is None:
        return None
    return {"@type": "QuantitativeValue", "value": value, "unitCode": unit}


def product_data(
    *,
    product: Product,
    detail: ProductDetail,
    variant: ProductVariant,
    path: Sequence[Category],
    quantities: Mapping[int, int | None],
    description: str,
    reviews: ProductReviews,
) -> SafeString:
    """Return the product, its offers and its breadcrumb trail as schema.org JSON.

    It names no brand, because the shop does not make the pieces. Several materials or
    colours are joined with a slash, the form Google documents, and what is not on file
    is left out.
    Every variant is listed as an offer with the return policy and, when it has a
    weight and is not freight-only, its delivery rates and times per country.

    Args:
        variant: The selected variant.
        path: Categories from the root down to the product's own.
        quantities: Available units per variant pk, from get_available_quantities.
        reviews: The published reviews the page shows.
    """
    name = without_article(product.name)
    url = absolute_url(reverse("shop:product", args=[product.slug]))
    countries = [place.country for place in list_delivery_destinations()]
    destinations: dict[int, list[DeliveryDestination]] = {}
    for offered in detail.variants:
        weight = offered.weight_grams
        if not offered.is_freight_only and weight and weight not in destinations:
            destinations[weight] = list_delivery_destinations(weight_grams=weight)
    piece = {
        "@type": "Product",
        "name": name,
        "url": url,
        "description": description,
        "sku": variant.sku,
        "offers": [
            _offer(
                product=product,
                variant=offered,
                url=url,
                countries=countries,
                destinations=[]
                if offered.is_freight_only
                else destinations.get(offered.weight_grams or 0, []),
                is_in_stock=is_sellable(quantities[offered.pk]),
            )
            for offered in detail.variants
        ],
    }
    measures = {
        "weight": measure(value=variant.weight_grams, unit="GRM"),
        "height": measure(value=variant.height_mm, unit="MMT"),
        "width": measure(value=variant.width_mm, unit="MMT"),
        "depth": measure(value=variant.depth_mm, unit="MMT"),
    }
    piece.update({key: value for key, value in measures.items() if value})
    piece.update(ratings(reviews=reviews))
    colours = next(
        (row.values for row in detail.attributes if row.attribute.slug == COLOUR_SLUG),
        [],
    )
    facts = {
        "image": [absolute_url(image.picture.src) for image in detail.gallery],
        "material": "/".join(get_exact_names(values=detail.materials)),
        "color": "/".join(get_exact_names(values=colours)),
        "category": " > ".join(category.name for category in path),
        "hasAdultConsideration": ADULT if product.is_adult else "",
    }
    piece.update({key: value for key, value in facts.items() if value})
    trail = breadcrumbs(
        crumbs=[
            *category_crumbs(path=path),
            (name, reverse("shop:product", args=[product.slug])),
        ]
    )
    return structured_data({"@graph": [piece, trail]})


def category_crumbs(*, path: Sequence[Category]) -> list[tuple[str, str]]:
    """Return the label and path of each category, for breadcrumbs.

    Args:
        path: Categories from the root down.
    """
    return [
        (category.name, reverse("shop:category", args=[category.slug]))
        for category in path
    ]


def _offer(
    *,
    product: Product,
    variant: ProductVariant,
    url: str,
    countries: Sequence[str],
    destinations: Sequence[DeliveryDestination],
    is_in_stock: bool,
) -> dict[str, Any]:
    """Return a variant as a schema.org Offer."""
    offer = {
        "@type": "Offer",
        "url": url,
        "sku": variant.sku,
        "price": str(variant.price),
        "priceCurrency": settings.STORE_CURRENCY,
        "availability": "https://schema.org/InStock"
        if is_in_stock
        else "https://schema.org/OutOfStock",
        "itemCondition": "https://schema.org/NewCondition",
        "seller": seller(),
        "hasMerchantReturnPolicy": return_policy(countries=countries),
    }
    if destinations:
        details = shipping_details(
            destinations=destinations, is_free=product.has_free_shipping
        )
        if details:
            offer["shippingDetails"] = details
    return offer


def _days(minimum: int, maximum: int) -> dict[str, Any]:
    """Return a range of days as a schema.org QuantitativeValue."""
    return {
        "@type": "QuantitativeValue",
        "minValue": minimum,
        "maxValue": maximum,
        "unitCode": "DAY",
    }
