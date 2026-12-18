import json
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from catalog.models import Category, Product, ProductType, ProductVariant
from catalog.selectors import ProductDetail
from common.testing import page_settings
from content.models import Post, Topic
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


@page_settings
class OurStoryPageTests(TestCase):
    """The museum page: a label for each listed piece, a link for each room that
    has somewhere to lead."""

    def page(self) -> str:
        response = self.client.get(reverse("shop:our-story"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def piece(self, slug: str, name: str, **fields: bool) -> Product:
        category, _ = Category.objects.get_or_create(name="Pieces", slug="pieces")
        product_type, _ = ProductType.objects.get_or_create(name="T", slug="t")
        product = Product.objects.create(
            name=name,
            slug=slug,
            category=category,
            product_type=product_type,
            description="A piece.",
            **{"is_published": True, **fields},
        )
        ProductVariant.objects.create(
            product=product,
            sku=slug,
            price=Decimal(100),
            weight_grams=1000,
            is_default=True,
        )
        return product

    def test_opens_with_every_room_and_no_piece(self) -> None:
        page = self.page()
        self.assertIn("A museum where everything is for sale.", page)
        self.assertEqual(page.count("data-room"), 7)
        self.assertNotIn("wall-label", page)
        self.assertNotIn("Also in the hall", page)

    def test_listed_piece_keeps_its_label_while_sold_out(self) -> None:
        self.piece("standing-heron", "Standing Heron")
        opening, label = self.page().split('class="wall-label"')
        self.assertIn(
            reverse("shop:product", args=["standing-heron"]), opening.rsplit("<a", 1)[1]
        )
        label = label.split("</a>")[0]
        self.assertIn("Standing Heron", label)
        self.assertIn("Sold out", label)

    def test_piece_in_two_rooms_has_a_label_in_each(self) -> None:
        self.piece("stag-on-rock", "Stag on Rock")
        self.assertEqual(self.page().count('class="wall-label"'), 2)

    def test_unpublished_and_adult_pieces_have_no_label(self) -> None:
        self.piece("standing-heron", "Standing Heron", is_published=False)
        self.piece("diana-the-huntress-2", "Diana the Huntress", is_adult=True)
        page = self.page()
        self.assertNotIn("wall-label", page)
        self.assertNotIn("Standing Heron", page)
        self.assertNotIn("Diana the Huntress", page)

    def test_piece_beside_a_room_is_linked_from_its_floor(self) -> None:
        self.piece("seated-greyhound", "Seated Greyhound")
        page = self.page()
        self.assertIn("Also in the hall", page)
        self.assertIn(reverse("shop:product", args=["seated-greyhound"]), page)
        self.assertNotIn("wall-label", page)

    def test_room_links_to_its_category_only_while_it_is_active(self) -> None:
        bronze = Category.objects.create(name="Bronze", slug="bronze")
        link = reverse("shop:category", args=["bronze"])
        self.assertIn(link, self.page())
        Category.objects.filter(pk=bronze.pk).update(is_active=False)
        self.assertNotIn(link, self.page())

    def test_foundry_links_to_its_story_once_it_is_published(self) -> None:
        post = Post.objects.create(
            title="How a bronze is cast",
            slug="how-a-bronze-is-cast",
            topic=Topic.objects.create(name="Craft", slug="craft"),
            standfirst="From wax to patina.",
        )
        link = reverse("blog:post", args=[post.slug])
        self.assertNotIn(link, self.page())
        Post.objects.filter(pk=post.pk).update(published_at=timezone.now())
        self.assertIn(link, self.page())
