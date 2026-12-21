import json
import re
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import (
    Category,
    Collection,
    CollectionProduct,
    Product,
    ProductType,
    ProductVariant,
)
from catalog.selectors import ProductDetail
from common.testing import page_settings
from content.models import Post, Spotlight, Topic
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
class ListingOrderPageTests(TestCase):
    def setUp(self) -> None:
        category = Category.objects.create(name="Bronze", slug="bronze")
        product_type = ProductType.objects.create(name="T", slug="t")
        self.goblin, self.heron, self.hook = (
            Product.objects.create(
                name=name,
                slug=name.lower(),
                category=category,
                product_type=product_type,
                is_published=True,
                published_at=timezone.now(),
                tier=tier,
            )
            for name, tier in (
                ("Goblin", Product.Tier.STANDARD),
                ("Heron", Product.Tier.FIRST),
                ("Hook", Product.Tier.LAST),
            )
        )
        for product in (self.goblin, self.heron, self.hook):
            ProductVariant.objects.create(
                product=product,
                sku=product.slug,
                price=Decimal(100),
                weight_grams=1000,
                is_default=True,
            )

    def test_a_category_opens_in_the_featured_order(self) -> None:
        page = self.client.get(reverse("shop:category", args=["bronze"]))
        self.assertEqual(page.context["sort"], "featured")
        self.assertEqual(
            list(page.context["products"]), [self.heron, self.goblin, self.hook]
        )
        self.assertContains(page, "Featured")

    def test_newest_can_still_be_chosen(self) -> None:
        page = self.client.get(
            reverse("shop:category", args=["bronze"]), {"sort": "newest"}
        )
        self.assertEqual(page.context["sort"], "newest")
        self.assertEqual(
            list(page.context["products"]), [self.hook, self.heron, self.goblin]
        )

    def test_a_collection_keeps_its_hand_order_then_follows_the_tiers(self) -> None:
        collection = Collection.objects.create(
            name="Picks", slug="picks", is_published=True
        )
        for product, position in ((self.goblin, 1), (self.heron, 1), (self.hook, 0)):
            CollectionProduct.objects.create(
                collection=collection, product=product, sortable_order=position
            )
        page = self.client.get(reverse("shop:collection", args=["picks"]))
        self.assertEqual(page.context["sort"], "selection")
        self.assertEqual(
            list(page.context["products"]), [self.hook, self.heron, self.goblin]
        )
        self.assertNotIn("featured", page.context["sorts"])


@page_settings
class ShopMenuTests(TestCase):
    def setUp(self) -> None:
        garden = Category.objects.create(name="Garden", slug="garden")
        rows = {
            name: Category.objects.create(name=name, slug=name.lower(), parent=garden)
            for name in ("Fountains", "Benches", "Sundials", "Urns")
        }
        Category.objects.filter(slug="sundials").update(is_active=False)
        product_type = ProductType.objects.create(name="T", slug="t")
        for name, category, fields in (
            ("Frog fountain", "Fountains", {}),
            ("Dial", "Sundials", {}),
            ("Draft urn", "Urns", {"is_published": False}),
            ("Nude urn", "Urns", {"is_adult": True}),
        ):
            Product.objects.create(
                name=name,
                slug=name.lower().replace(" ", "-"),
                category=rows[category],
                product_type=product_type,
                **{"is_published": True, **fields},
            )
        for order in range(1, 7):
            Category.objects.create(
                name=f"Theme {order}", slug=f"theme-{order}", sortable_order=order
            )

    def test_the_menu_lists_every_theme_with_its_subcategories_that_hold_pieces(
        self,
    ) -> None:
        page = self.client.get(reverse("shop:catalog"))
        menu = page.content.decode().split('id="site-menu"')[1].split("</nav>")[0]
        self.assertIn(reverse("shop:category", args=["fountains"]), menu)
        for slug in ("sundials", "benches", "urns"):
            with self.subTest(slug=slug):
                self.assertNotIn(reverse("shop:category", args=[slug]), menu)
        self.assertIn(reverse("shop:category", args=["theme-6"]), menu)
        self.assertIn("All pieces", menu)

    def test_a_theme_without_a_photo_shows_a_subcategory_s(self) -> None:
        Category.objects.filter(slug="fountains").update(
            image=f"catalog/category/{'a' * 32}.webp"
        )
        page = self.client.get(reverse("shop:catalog"))
        menu = page.content.decode().split('id="site-menu"')[1].split("</nav>")[0]
        self.assertIn(f"CACHE/images/catalog/category/{'a' * 32}/", menu)


@page_settings
class HighlightPhotoPageTests(TestCase):
    """The category banner, the lead tile and the piece in focus, with and without
    the photos made for one screen size."""

    def setUp(self) -> None:
        self.category = Category.objects.create(name="Garden", slug="garden")
        self.product = Product.objects.create(
            name="Fountain",
            slug="fountain",
            category=self.category,
            product_type=ProductType.objects.create(name="T", slug="t"),
            description="A bronze fountain.",
            is_published=True,
        )
        ProductVariant.objects.create(
            product=self.product,
            sku="F-1",
            price=Decimal(100),
            weight_grams=1000,
            is_default=True,
        )

    def photo(self, folder: str, name: str) -> str:
        return f"{folder}/{name * 32}.webp"

    def renditions(self, name: str) -> str:
        return f"CACHE/images/{name.removesuffix('.webp')}/"

    def banner(self, **photos: str) -> str:
        Category.objects.filter(pk=self.category.pk).update(**photos)
        page = self.client.get(reverse("shop:category", args=["garden"]))
        self.assertEqual(page.status_code, 200)
        pictures = re.findall(
            r"<picture>.*?</picture>", page.content.decode(), re.DOTALL
        )
        return next((one for one in pictures if 'fetchpriority="high"' in one), "")

    def home_page(self, **photos: str) -> str:
        Spotlight.objects.bulk_create(
            [
                Spotlight(
                    product=self.product,
                    title="In *focus.*",
                    button_label="Meet it",
                    image=self.photo("content/spotlight", "a"),
                    **photos,
                )
            ]
        )
        page = self.client.get(reverse("shop:home"))
        self.assertEqual(page.status_code, 200)
        return page.content.decode()

    def test_banner_uses_the_page_photo_until_it_has_its_own(self) -> None:
        tile = self.photo("catalog/category", "a")
        banner = self.banner(image=tile)
        self.assertEqual(banner.count('media="(min-width: 768px)"'), 3)
        self.assertEqual(banner.count(self.renditions(tile)), banner.count("/media/"))

    def test_banner_shows_its_wide_photo_and_its_phone_photo(self) -> None:
        tile, wide, phone = (self.photo("catalog/category", name) for name in "abc")
        banner = self.banner(image=tile, banner_image=wide, banner_mobile_image=phone)
        desktop, phones = banner.split("<source type=", 1)
        self.assertNotIn(self.renditions(tile), banner)
        self.assertEqual(desktop.count(self.renditions(wide)), desktop.count("/media/"))
        self.assertEqual(phones.count(self.renditions(phone)), phones.count("/media/"))

    def test_category_without_a_photo_has_no_banner(self) -> None:
        self.assertEqual(self.banner(), "")

    def test_lead_tile_shows_the_lead_piece_on_its_photo(self) -> None:
        lead = self.photo("catalog/category", "d")
        Category.objects.filter(pk=self.category.pk).update(
            lead_product=self.product, lead_image=lead
        )
        page = self.client.get(reverse("shop:category", args=["garden"]))
        tile = page.content.decode().split('id="lead"')[1].split("</li>")[0]
        self.assertIn(self.renditions(lead), tile)
        self.assertIn("Fountain", tile)

    def test_piece_in_focus_adds_the_wide_photo_for_wide_screens(self) -> None:
        wide = self.photo("content/spotlight", "b")
        page = self.home_page(wide_image=wide)
        self.assertEqual(page.count('media="(min-width: 1536px)"'), 3)
        self.assertIn(self.renditions(wide), page)

    def test_piece_in_focus_without_a_wide_photo(self) -> None:
        page = self.home_page()
        self.assertNotIn("(min-width: 1536px)", page)
        self.assertIn(self.renditions(self.photo("content/spotlight", "a")), page)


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


@page_settings
class LegalPagesTests(TestCase):
    """Terms, privacy and cookies share one layout and leave no draft marks."""

    pages = ("terms", "privacy", "cookies")

    def test_each_page_uses_the_shared_layout(self) -> None:
        for name in self.pages:
            with self.subTest(page=name):
                response = self.client.get(reverse(f"shop:{name}"))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "shop/pages/legal.html")
                page = response.content.decode()
                tabs = re.findall(r'<a href="([^"]+)"\s+aria-current="page"', page)
                self.assertEqual(tabs, [reverse(f"shop:{name}")])
                self.assertNotIn("<mark", page)

    def test_each_section_is_listed_and_numbered(self) -> None:
        for name in self.pages:
            with self.subTest(page=name):
                response = self.client.get(reverse(f"shop:{name}"))
                page = response.content.decode()
                for number, section in enumerate(response.context["sections"], 1):
                    self.assertIn(f'id="section-{number}"', page)
                    self.assertEqual(page.count(f'href="#section-{number}"'), 2)
                    self.assertTrue(section.get("paragraphs") or section.get("rows"))

    def test_privacy_shows_its_short_version_and_rows(self) -> None:
        page = self.client.get(reverse("shop:privacy")).content.decode()
        self.assertIn("We never sell your data", page)
        self.assertIn("<dt", page)
        self.assertIn('href="https://mxroute.com/terms" target="_blank"', page)
        self.assertNotIn("&lt;a href", page)
        self.assertIn("Kept as our sales records", page)


statistics_only = override_settings(
    POSTHOG_ENABLED=True,
    POSTHOG_PROJECT_TOKEN="phc_test",
    META_PIXEL_ENABLED=False,
    TIKTOK_PIXEL_ENABLED=False,
    PINTEREST_TAG_ENABLED=False,
)


@page_settings
@statistics_only
class ConsentBannerTests(TestCase):
    """The cookie wall asks for a yes first and keeps refusal under Manage cookies."""

    def banner(self, name: str) -> str:
        page = self.client.get(reverse(f"shop:{name}")).content.decode()
        found = re.search(r"<dialog data-consent=.*?</dialog>", page, re.DOTALL)
        return found.group() if found else ""

    def test_the_first_step_offers_accept_and_manage_only(self) -> None:
        banner = self.banner("contact")
        self.assertRegex(banner, r'^<dialog data-consent="statistics\s*"')
        self.assertNotIn("data-consent-quiet", banner)
        last_ask = banner.rindex('data-consent-step="ask"')
        last_manage = banner.rindex('data-consent-step="manage"')
        offered, managed = banner[last_ask:last_manage], banner[last_manage:]
        self.assertIn("data-consent-accept", offered)
        self.assertIn("data-consent-manage", offered)
        self.assertNotIn("data-consent-decline", banner[:last_manage])
        self.assertNotIn("data-consent-save", banner[:last_manage])
        self.assertRegex(managed, r'^data-consent-step="manage"\s+hidden')
        self.assertIn("data-consent-decline", managed)
        self.assertIn("data-consent-save", managed)

    @override_settings(META_PIXEL_ENABLED=True, META_PIXEL_ID="1")
    def test_each_choice_on_offer_comes_ticked(self) -> None:
        banner = self.banner("contact")
        self.assertRegex(banner, r'^<dialog data-consent="statistics ads-meta"')
        boxes = re.findall(r"<input[^>]*data-consent-purpose[^>]*>", banner)
        values = [value for box in boxes for value in re.findall(r'value="(.+?)"', box)]
        self.assertEqual(values, ["statistics", "ads-meta"])
        for box in boxes:
            self.assertRegex(box, r"\schecked\s")

    def test_the_bar_does_not_lock_the_pages_it_links_to(self) -> None:
        for name in ("terms", "privacy", "cookies"):
            with self.subTest(page=name):
                self.assertIn("data-consent-quiet", self.banner(name))
        for name in ("contact", "delivery"):
            with self.subTest(page=name):
                banner = self.banner(name)
                self.assertIn("data-consent-accept", banner)
                self.assertNotIn("data-consent-quiet", banner)

    @override_settings(POSTHOG_ENABLED=False)
    def test_nothing_is_asked_while_statistics_and_ads_are_off(self) -> None:
        page = self.client.get(reverse("shop:contact")).content.decode()
        self.assertNotIn("data-consent", page)
