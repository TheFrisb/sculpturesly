from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.templatetags.static import static
from django.urls import reverse

from common.seo import SITE_NAME, absolute_url
from reviews.models import MAX_RATING
from reviews.selectors import ProductReviews
from shipping.selectors import HANDLING_DAYS, DeliveryDestination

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


def _days(minimum: int, maximum: int) -> dict[str, Any]:
    """Return a range of days as a schema.org QuantitativeValue."""
    return {
        "@type": "QuantitativeValue",
        "minValue": minimum,
        "maxValue": maximum,
        "unitCode": "DAY",
    }
