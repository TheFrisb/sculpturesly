import json
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from catalog.models import Product, ProductVariant
from catalog.selectors import ProductDetail
from reviews.selectors import ProductReviews
from shipping.selectors import DeliveryDestination
from shop.markup import product_data


class ProductDataTests(SimpleTestCase):
    def test_freight_only_variant_states_no_parcel_rates(self) -> None:
        product = Product(name="Heron", slug="heron")
        parcel, freight = (
            ProductVariant(
                pk=pk,
                product=product,
                sku=sku,
                price=Decimal(10),
                weight_grams=20_000,
                is_freight_only=is_freight_only,
            )
            for pk, sku, is_freight_only in ((1, "PARCEL", False), (2, "FREIGHT", True))
        )
        rate = DeliveryDestination(
            country="NL",
            name="Netherlands",
            min_delivery_days=1,
            max_delivery_days=2,
            price=Decimal(5),
        )
        with patch("shop.markup.list_delivery_destinations", return_value=[rate]):
            data = product_data(
                product=product,
                detail=ProductDetail(
                    product=product,
                    variants=[parcel, freight],
                    variant=parcel,
                    images=[],
                    attributes=[],
                ),
                variant=parcel,
                path=[],
                quantities={1: 1, 2: 1},
                description="",
                reviews=ProductReviews(count=0, average=None, stars=0, reviews=()),
            )
        start, end = data.index("{"), data.rindex("}") + 1
        graph = json.loads(data[start:end])["@graph"]
        offers = {offer["sku"]: offer for offer in graph[0]["offers"]}
        self.assertIn("shippingDetails", offers["PARCEL"])
        self.assertNotIn("shippingDetails", offers["FREIGHT"])
