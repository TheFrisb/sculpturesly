import json
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from catalog.models import Category, Product, ProductType, ProductVariant
from catalog.selectors import ProductDetail
from common.testing import page_settings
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


@page_settings
class AdultProductPageTests(TestCase):
    def setUp(self) -> None:
        category = Category.objects.create(name="Statues", slug="statues")
        product_type = ProductType.objects.create(name="T", slug="t")
        self.listed, self.adult = (
            Product.objects.create(
                name=name,
                slug=slug,
                category=category,
                product_type=product_type,
                description="A bronze piece.",
                is_published=True,
                is_adult=is_adult,
            )
            for name, slug, is_adult in (
                ("Standing Heron", "standing-heron", False),
                ("Reclining Couple", "reclining-couple", True),
            )
        )
        for product in (self.listed, self.adult):
            ProductVariant.objects.create(
                product=product,
                sku=product.slug,
                price=Decimal(100),
                weight_grams=1000,
                is_default=True,
            )

    def test_page_opens_by_link(self) -> None:
        page = self.client.get(reverse("shop:product", args=[self.adult.slug]))
        self.assertEqual(page.status_code, 200)

    def test_category_and_sitemap_leave_it_out(self) -> None:
        page = self.client.get(reverse("shop:category", args=["statues"]))
        self.assertEqual(list(page.context["products"]), [self.listed])
        sitemap = self.client.get("/sitemap.xml").content.decode()
        self.assertIn(self.listed.slug, sitemap)
        self.assertNotIn(self.adult.slug, sitemap)

    def test_saved_page_keeps_it(self) -> None:
        page = self.client.get(
            reverse("shop:saved"),
            {"saved": str(self.adult.pk)},
            headers={"HX-Request-Type": "partial"},
        )
        self.assertEqual(page.context["saved"], [self.adult])
        self.assertEqual(page.context["saved_missing"], [])
