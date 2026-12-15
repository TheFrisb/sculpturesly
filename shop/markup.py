from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.templatetags.static import static
from django.urls import reverse
from django.utils.safestring import SafeString

from catalog.models import Category, Product, ProductVariant
from catalog.selectors import ProductDetail
from catalog.templatetags.pieces import names
from common.seo import SITE_NAME, absolute_url, structured_data
from common.templatetags.formats import without_article
from reviews.models import MAX_RATING
from reviews.selectors import ProductReviews
from shipping.selectors import (
    HANDLING_DAYS,
    DeliveryDestination,
    list_delivery_destinations,
)
from suppliers.selectors import is_sellable

BRAND = SITE_NAME
RETURN_DAYS = 14
RETURN_COUNTRY = "NL"
LOGO = "shop/favicon.svg"


def store_id() -> str:
    """Return the @id the shop's OnlineStore node carries on every page."""
    return absolute_url("/#store")


def store(*, countries: Sequence[str]) -> dict[str, Any]:
    """Return the shop as a schema.org OnlineStore with its return policy.

    Args:
        countries: Codes of the countries we deliver to.
    """
    return {
        "@type": "OnlineStore",
        "@id": store_id(),
        "name": SITE_NAME,
        "url": absolute_url(reverse("shop:home")),
        "logo": absolute_url(static(LOGO)),
        "hasMerchantReturnPolicy": return_policy(countries=countries),
    }


def return_policy(*, countries: Sequence[str]) -> dict[str, Any]:
    """Return the returns page's promise as a schema.org MerchantReturnPolicy.

    RETURN_DAYS from delivery, sent back by post to RETURN_COUNTRY at the
    customer's cost, for a full refund.

    Args:
        countries: Codes of the countries we deliver to.
    """
    return {
        "@type": "MerchantReturnPolicy",
        "applicableCountry": list(countries),
        "returnPolicyCountry": RETURN_COUNTRY,
        "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow",
        "merchantReturnDays": RETURN_DAYS,
        "returnMethod": "https://schema.org/ReturnByMail",
        "returnFees": "https://schema.org/ReturnFeesCustomerResponsibility",
        "refundType": "https://schema.org/FullRefund",
        "merchantReturnLink": absolute_url(reverse("shop:returns")),
    }


def shipping_details(
    *, destinations: Sequence[DeliveryDestination], is_free: bool
) -> list[dict[str, Any]]:
    """Return a piece's delivery as schema.org OfferShippingDetails.

    Countries with the same price and delivery days share one entry, because an
    entry holds one rate.

    Args:
        destinations: The piece's rate per country, from list_delivery_destinations
            with its weight.
        is_free: Whether the piece travels at our cost.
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
    """Return a product's published reviews as schema.org aggregateRating and review.

    Empty when there are none, so a product without reviews claims no rating.

    Args:
        reviews: The product's reviews, as the page shows them.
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


def breadcrumbs(*, crumbs: Sequence[tuple[str, str]]) -> dict[str, Any]:
    """Return a page's trail from the home page as a schema.org BreadcrumbList.

    Args:
        crumbs: Label and path of each page on the way, the page itself last.
    """
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": position,
                "name": label,
                "item": absolute_url(path),
            }
            for position, (label, path) in enumerate(
                [("Home", reverse("shop:home")), *crumbs], start=1
            )
        ],
    }


def measure(*, value: int | None, unit: str) -> dict[str, Any] | None:
    """Return a size or weight as a schema.org QuantitativeValue, None staying None.

    Args:
        value: The amount.
        unit: Its UN/CEFACT code, such as MMT for millimetres or GRM for grams.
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

    variant is the one shown; every variant of the product is listed as an offer
    with the return policy and, unless it travels by freight, what its delivery
    costs and how long it takes in each country. The published reviews the page
    shows come with their average rating.

    Args:
        product: Product the page shows.
        detail: Its gallery, variants and materials.
        variant: The variant shown.
        path: Categories from the root down to the product's own.
        quantities: Units for sale per variant pk, from get_available_quantities.
        description: The page's meta description.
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
        "image": [absolute_url(image.picture.src) for image in detail.gallery],
        "description": description,
        "sku": variant.sku,
        "brand": {"@type": "Brand", "name": BRAND},
        "offers": [
            _offer(
                product=product,
                variant=offered,
                url=url,
                countries=countries,
                destinations=destinations.get(offered.weight_grams or 0, []),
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
    if detail.materials:
        piece["material"] = names(detail.materials)
    if product.category is not None:
        piece["category"] = product.category.name
    trail = breadcrumbs(
        crumbs=[
            *category_crumbs(path=path),
            (name, reverse("shop:product", args=[product.slug])),
        ]
    )
    return structured_data({"@graph": [piece, trail]})


def category_crumbs(*, path: Sequence[Category]) -> list[tuple[str, str]]:
    """Return a label and path per category on path, for breadcrumbs.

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
    """Return one variant as a schema.org Offer sold by the shop."""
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
        "seller": {"@id": store_id()},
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
