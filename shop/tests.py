import json
import re
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import Address
from cart.models import Cart, CartLine
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionProduct,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductVariant,
)
from catalog.selectors import Facet, FacetOption, ProductDetail
from catalog.testing import make_piece, make_product
from common.testing import FRAGMENT, page_settings
from content.models import Hero, Post, SelectedPiece, Spotlight, Topic
from mailer.models import OutboundEmail
from orders.models import Order, OrderLine
from orders.testing import make_order
from reviews.models import Review, ReviewInvite
from reviews.selectors import ProductReviews
from shipping.selectors import DeliveryDestination
from shop.markup import product_data
from suppliers.models import Supplier, SupplierStock

CONTACT_DETAILS = {"name": "Ada", "email": "ada@example.com", "message": "Hello."}


def photo(folder: str, name: str) -> str:
    return f"{folder}/{name * 32}.webp"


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
        self.listed = make_piece(
            "Standing Heron", category=category, description="A bronze piece."
        )
        self.adult = make_piece(
            "Reclining Couple",
            category=category,
            description="A bronze piece.",
            is_adult=True,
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
            headers=FRAGMENT,
        )
        self.assertEqual(page.context["saved"], [self.adult])
        self.assertEqual(page.context["saved_missing"], [])

    def test_saved_page_ignores_what_is_no_product_id(self) -> None:
        page = self.client.get(
            reverse("shop:saved"),
            {"saved": f"x,,²,{'9' * 5000},{self.adult.pk},{self.adult.pk}"},
            headers=FRAGMENT,
        )
        self.assertEqual(page.context["saved"], [self.adult])
        self.assertEqual(page.context["saved_missing"], [])


@page_settings
class ListingOrderPageTests(TestCase):
    def setUp(self) -> None:
        category = Category.objects.create(name="Bronze", slug="bronze")
        self.goblin, self.heron, self.hook = (
            make_piece(name, category=category, tier=tier, published_at=timezone.now())
            for name, tier in (
                ("Goblin", Product.Tier.STANDARD),
                ("Heron", Product.Tier.FIRST),
                ("Hook", Product.Tier.LAST),
            )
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
class FilterBarTests(TestCase):
    def page(self, count: int, *, empty: int = 0) -> Any:
        facets = [
            Facet(
                key=f"facet-{number}",
                label=f"Facet {number}",
                options=[
                    FacetOption(
                        value="a", label="A", count=1, is_selected=number in (1, 7)
                    )
                ]
                if number != empty
                else [],
            )
            for number in range(1, count + 1)
        ]
        with patch("shop.views.listing.get_product_facets", return_value=facets):
            return self.client.get(reverse("shop:catalog"))

    def test_six_filters_stand_side_by_side(self) -> None:
        page = self.page(6)
        self.assertContains(page, 'id="facet-facet-', count=6)
        self.assertNotContains(page, "More filters")

    def test_from_seven_on_the_last_cell_holds_the_rest_and_counts_them(self) -> None:
        page = self.page(7)
        bar, rest = page.content.decode().split('id="facet-more"')
        shown = [re.findall(r'id="facet-facet-(\d)"', part) for part in (bar, rest)]
        self.assertEqual(shown, [["1", "2", "3", "4", "5"], ["6", "7"]])
        self.assertRegex(rest, r"More filters\s*<span[^>]*>1</span>")
        self.assertContains(page, "data-filters-more", count=1)

    def test_a_filter_without_options_is_switched_off_in_its_place(self) -> None:
        for count, empty in ((7, 7), (7, 2)):
            with self.subTest(empty=empty):
                page = self.page(count, empty=empty).content.decode()
                self.assertIn('id="facet-more"', page)
                self.assertEqual(
                    re.findall(r'id="facet-facet-(\d)"\s+inert', page), [str(empty)]
                )

    def test_a_chosen_option_is_shown_with_the_name_of_its_filter(self) -> None:
        page = self.page(2)
        self.assertEqual(
            [chip["label"] for chip in page.context["chips"]], ["Facet 1: A"]
        )
        self.assertContains(page, 'aria-label="Remove Facet 1: A"')

    def test_a_page_without_filters_offers_only_the_order(self) -> None:
        for count, offers_filters in ((0, False), (1, True)):
            with self.subTest(count=count):
                page = self.page(count).content.decode()
                form = page.split('id="filters"')[1].split("</form>")[0]
                self.assertEqual("Filter &amp; sort" in form, offers_filters)
                self.assertEqual("Clear all" in form, offers_filters)
                self.assertIn('id="facet-sort"', form)


@page_settings
class PieceFactsPageTests(TestCase):
    def test_each_value_of_a_fact_keeps_its_name(self) -> None:
        subject = Attribute.objects.create(name="Subject", slug="subject")
        piece = make_piece("Spartan")
        for name in ("Men", "Soldiers & knights", "Cars, bikes & planes"):
            value = AttributeValue.objects.create(
                attribute=subject, name=name, slug=slugify(name)
            )
            ProductAttributeValue.objects.create(product=piece, value=value)
        page = self.client.get(reverse("shop:product", args=["spartan"]))
        self.assertInHTML(
            "<dd class='text-right'>"
            "Cars, bikes &amp; planes&nbsp;· Men&nbsp;· Soldiers &amp; knights</dd>",
            page.content.decode(),
        )

    def test_a_material_is_not_listed_beside_a_more_exact_one(self) -> None:
        material = Attribute.objects.create(name="Material", slug="material")
        piece = make_piece("Moth Vase")
        for name in ("Glass", "Cameo glass"):
            value = AttributeValue.objects.create(
                attribute=material, name=name, slug=slugify(name)
            )
            ProductAttributeValue.objects.create(product=piece, value=value)
        page = self.client.get(reverse("shop:product", args=["moth-vase"]))
        self.assertInHTML(
            "<dd class='text-right'>Cameo glass</dd>", page.content.decode()
        )


@page_settings
class ShopMenuTests(TestCase):
    def setUp(self) -> None:
        garden = Category.objects.create(name="Garden", slug="garden")
        rows = {
            name: Category.objects.create(name=name, slug=name.lower(), parent=garden)
            for name in ("Fountains", "Benches", "Sundials", "Urns")
        }
        Category.objects.filter(slug="sundials").update(is_active=False)
        for name, category, fields in (
            ("Frog fountain", "Fountains", {}),
            ("Dial", "Sundials", {}),
            ("Draft urn", "Urns", {"is_published": False}),
            ("Nude urn", "Urns", {"is_adult": True}),
        ):
            make_product(name, category=rows[category], **fields)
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
        self.product = make_piece(
            "Fountain", category=self.category, description="A bronze fountain."
        )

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
                    image=photo("content/spotlight", "a"),
                    **photos,
                )
            ]
        )
        page = self.client.get(reverse("shop:home"))
        self.assertEqual(page.status_code, 200)
        return page.content.decode()

    def test_banner_uses_the_page_photo_until_it_has_its_own(self) -> None:
        tile = photo("catalog/category", "a")
        banner = self.banner(image=tile)
        self.assertEqual(banner.count('media="(min-width: 768px)"'), 3)
        self.assertEqual(banner.count(self.renditions(tile)), banner.count("/media/"))

    def test_banner_shows_its_wide_photo_and_its_phone_photo(self) -> None:
        tile, wide, phone = (photo("catalog/category", name) for name in "abc")
        banner = self.banner(image=tile, banner_image=wide, banner_mobile_image=phone)
        desktop, phones = banner.split("<source type=", 1)
        self.assertNotIn(self.renditions(tile), banner)
        self.assertEqual(desktop.count(self.renditions(wide)), desktop.count("/media/"))
        self.assertEqual(phones.count(self.renditions(phone)), phones.count("/media/"))

    def test_category_without_a_photo_has_no_banner(self) -> None:
        self.assertEqual(self.banner(), "")

    def test_lead_tile_shows_the_lead_piece_on_its_photo(self) -> None:
        lead = photo("catalog/category", "d")
        Category.objects.filter(pk=self.category.pk).update(
            lead_product=self.product, lead_image=lead
        )
        page = self.client.get(reverse("shop:category", args=["garden"]))
        tile = page.content.decode().split('id="lead"')[1].split("</li>")[0]
        self.assertIn(self.renditions(lead), tile)
        self.assertIn("Fountain", tile)

    def test_piece_in_focus_adds_the_wide_photo_for_wide_screens(self) -> None:
        wide = photo("content/spotlight", "b")
        page = self.home_page(wide_image=wide)
        self.assertEqual(page.count('media="(min-width: 1536px)"'), 3)
        self.assertIn(self.renditions(wide), page)

    def test_piece_in_focus_without_a_wide_photo(self) -> None:
        page = self.home_page()
        self.assertNotIn("(min-width: 1536px)", page)
        self.assertIn(self.renditions(photo("content/spotlight", "a")), page)


@page_settings
class HomeHeroPageTests(TestCase):
    def setUp(self) -> None:
        self.product = make_piece("Fountain")

    def home_page(self, *titles: str) -> str:
        Hero.objects.bulk_create(
            [
                Hero(
                    title=title,
                    button_label="Explore",
                    button_url="/category/",
                    image=photo("content/hero", "a"),
                    mobile_image=photo("content/hero", "b"),
                    sortable_order=order,
                )
                for order, title in enumerate(titles)
            ]
        )
        page = self.client.get(reverse("shop:home"))
        self.assertEqual(page.status_code, 200)
        return page.content.decode()

    def test_one_hero_is_a_plain_photo_without_a_carousel(self) -> None:
        page = self.home_page("Say *less.*")
        self.assertEqual(page.count('fetchpriority="high"'), 1)
        self.assertEqual(page.count("<h1"), 1)
        self.assertNotIn("data-hero-template", page)
        self.assertNotIn("data-hero-controls", page)
        self.assertNotIn('aria-roledescription="carousel"', page)

    def test_later_heroes_wait_in_templates_with_a_dot_each(self) -> None:
        page = self.home_page("Say *less.*", "Stand *still.*", "Cast *once.*")
        lead, later = page.split("<template data-hero-template>", 1)
        self.assertEqual(page.count("<template data-hero-template>"), 2)
        self.assertEqual(page.count('fetchpriority="high"'), 1)
        self.assertIn('fetchpriority="high"', lead)
        self.assertEqual(page.count("<h1"), 1)
        self.assertIn("<h1", lead)
        self.assertEqual(page.count("data-hero-dot"), 3)
        self.assertIn('aria-label="Slide 2: Stand still."', page)
        self.assertIn('aria-label="2 of 3"', later)
        self.assertIn('aria-roledescription="carousel"', page)

    def test_selected_piece_shows_its_own_photo_before_the_cut_out(self) -> None:
        cover = photo("content/selectedpiece", "c")
        cut_out = photo("catalog/productimage", "d")
        ProductImage.objects.bulk_create(
            [ProductImage(product=self.product, image=cut_out)]
        )
        SelectedPiece.objects.bulk_create(
            [SelectedPiece(product=self.product, image=cover)]
        )
        page = self.home_page("Say *less.*")
        card = page.split("Four we would")[1].split("</article>")[0]
        first, second = re.findall(r"<picture.*?</picture>", card, re.DOTALL)
        self.assertIn(cover.removesuffix(".webp"), first)
        self.assertIn(cut_out.removesuffix(".webp"), second)
        self.assertIn("pointer-coarse:hidden", card)


@page_settings
class OurStoryPageTests(TestCase):
    def page(self) -> str:
        response = self.client.get(reverse("shop:our-story"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def piece(self, slug: str, name: str, **fields: bool) -> Product:
        category, _ = Category.objects.get_or_create(name="Pieces", slug="pieces")
        return make_piece(
            name, slug=slug, category=category, description="A piece.", **fields
        )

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


@page_settings
class CartNoticeTests(TestCase):
    def setUp(self) -> None:
        category = Category.objects.create(name="Garden", slug="garden")
        self.heron, self.crane = (
            ProductVariant.objects.get(
                product=make_piece(
                    name, slug=slug, category=category, description="A bronze piece."
                )
            )
            for name, slug in (
                ("The Standing Heron", "standing-heron"),
                ("Dancing Crane", "dancing-crane"),
            )
        )
        supplier = Supplier.objects.create(
            name="Foundry", slug="foundry", code="F", country="NL"
        )
        for variant in (self.heron, self.crane):
            SupplierStock.objects.create(supplier=supplier, variant=variant, quantity=5)

    def add(self, variant: ProductVariant, quantity: int = 1) -> str:
        response = self.client.post(
            reverse("shop:cart-add"),
            {"variant": variant.pk, "quantity": quantity},
            headers=FRAGMENT,
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def notice(self, drawer: str) -> str:
        found = re.search(
            r"<div data-cart-notice.*?(?=<p data-cart-error)", drawer, re.DOTALL
        )
        return found.group() if found else ""

    def test_the_notice_names_the_piece_that_was_added(self) -> None:
        notice = self.notice(self.add(self.heron))
        self.assertIn("data-shown", notice)
        self.assertIn("Added to your cart", notice)
        self.assertIn("Standing Heron", notice)
        self.assertNotIn("in your cart", notice)

    def test_the_notice_counts_a_line_that_already_held_the_piece(self) -> None:
        self.add(self.heron)
        notice = self.notice(self.add(self.heron))
        self.assertIn("Standing Heron", notice)
        self.assertIn("2 in your cart", notice)

    def test_the_notice_leaves_the_count_out_when_several_start_a_line(self) -> None:
        self.assertNotIn("in your cart", self.notice(self.add(self.heron, quantity=2)))

    def test_a_removed_piece_can_still_be_put_back(self) -> None:
        self.add(self.heron)
        line = CartLine.objects.get()
        response = self.client.post(
            reverse("shop:cart-line", args=[line.pk]),
            {"quantity": 0},
            headers=FRAGMENT,
        )
        notice = self.notice(response.content.decode())
        self.assertIn("Standing Heron removed.", notice)
        self.assertIn("Undo", notice)
        self.assertNotIn("Added to your cart", notice)

    def test_a_cart_ordered_in_another_tab_says_so(self) -> None:
        ordered = Cart.objects.create()
        Cart.objects.filter(pk=ordered.pk).delete()
        with patch("shop.views.cart.get_or_create_request_cart", return_value=ordered):
            drawer = self.add(self.heron)
        self.assertIn("This cart was already ordered.", drawer)
        self.assertNotIn("Added to your cart", self.notice(drawer))
        self.assertFalse(CartLine.objects.exists())

    def test_the_drawer_suggests_no_other_piece(self) -> None:
        drawer = self.add(self.heron)
        self.assertNotIn("cart-suggestions-title", drawer)
        self.assertNotIn("Dancing Crane", drawer)


@page_settings
class ContactPageTests(TestCase):
    def checked(self, page: str) -> list[str]:
        radios = re.findall(r'<input type="radio"[^>]*name="subject"[^>]*>', page)
        self.assertEqual(len(radios), 4)
        return [
            value
            for radio in radios
            if re.search(r"\schecked\s", radio)
            for value in re.findall(r'value="(.+?)"', radio)
        ]

    def block(self, page: str, topics: str) -> str:
        found = re.search(rf'<fieldset data-contact-for="{topics}"[^>]*>', page)
        return found.group() if found else ""

    def send(self, **fields: str) -> tuple[str, list[str]]:
        with patch("shop.views.pages.notify_contact_message") as notify:
            response = self.client.post(
                reverse("shop:contact"), {**CONTACT_DETAILS, **fields}, headers=FRAGMENT
            )
        self.assertEqual(response.status_code, 200)
        return response.content.decode(), [
            call.kwargs["subject"] for call in notify.call_args_list
        ]

    def test_a_link_preselects_its_topic_and_shows_the_order_number(self) -> None:
        page = self.client.get(reverse("shop:contact"), {"subject": "order"})
        page = page.content.decode()
        self.assertEqual(self.checked(page), ["order"])
        self.assertNotRegex(self.block(page, "order delivery"), r"\shidden\s")
        self.assertRegex(self.block(page, "other"), r"\shidden\s+disabled\s")

    def test_the_page_opens_with_no_topic_and_neither_extra_field(self) -> None:
        page = self.client.get(reverse("shop:contact")).content.decode()
        self.assertEqual(self.checked(page), [])
        for topics in ("other", "order delivery"):
            with self.subTest(block=topics):
                self.assertRegex(self.block(page, topics), r"\shidden\s+disabled\s")

    def test_something_else_needs_a_subject(self) -> None:
        form, notified = self.send(subject="other", other_subject="  ")
        self.assertIn("Tell us what it is about", form)
        self.assertEqual(self.checked(form), ["other"])
        self.assertNotRegex(self.block(form, "other"), r"\shidden\s")
        self.assertNotIn("Message sent", form)
        self.assertEqual(notified, [])
        self.assertFalse(OutboundEmail.objects.exists())

    def test_the_typed_subject_goes_to_the_inbox_and_nowhere_else(self) -> None:
        form, notified = self.send(subject="other", other_subject="A commission")
        self.assertIn("Message sent", form)
        email = OutboundEmail.objects.get()
        self.assertTrue(email.subject.startswith("A commission: message from Ada"))
        self.assertIn("About: A commission", email.body_text)
        self.assertNotIn("other_subject", email.body_text)
        self.assertEqual(notified, ["Something else"])
        self.assertNotIn("A commission", form)

    def test_a_typed_subject_arrives_as_one_line(self) -> None:
        self.send(subject="other", other_subject="A commission\r\nBcc:  x@example.com")
        email = OutboundEmail.objects.get()
        self.assertIn("About: A commission Bcc: x@example.com\n", email.body_text)
        self.assertTrue(email.subject.startswith("A commission Bcc: x@example.com:"))

    def test_another_topic_asks_for_no_subject_and_drops_a_posted_one(self) -> None:
        form, notified = self.send(subject="order", order_number="1042")
        self.assertIn("Message sent", form)
        self.assertEqual(notified, ["An order I placed"])
        self.send(subject="piece", other_subject="A commission")
        first, second = OutboundEmail.objects.order_by("pk")
        self.assertTrue(first.subject.startswith("An order I placed: message from"))
        self.assertIn("Order number: 1042", first.body_text)
        self.assertIn("About: A piece I'm considering", second.body_text)
        self.assertNotIn("A commission", second.body_text + second.body_html)

    def test_a_message_without_a_topic_is_refused_once_for_the_group(self) -> None:
        form, notified = self.send()
        self.assertEqual(form.count("Choose a subject</p>"), 1)
        self.assertRegex(form, r'<fieldset data-field[^>]*aria-invalid="true"')
        self.assertEqual(notified, [])
        self.assertFalse(OutboundEmail.objects.exists())


@page_settings
@override_settings(DEBUG=False)
class MalformedCartPostTests(TestCase):
    def test_a_malformed_cart_post_answers_with_the_error_page(self) -> None:
        for name, args in (("shop:cart-add", ()), ("shop:cart-line", (1,))):
            with self.subTest(name=name), self.assertLogs("django.request", "WARNING"):
                response = self.client.post(reverse(name, args=args))
                self.assertContains(response, "Error 400", status_code=400)
                self.assertTemplateUsed(response, "400.html")


@page_settings
class ReviewPageTests(TestCase):
    def setUp(self) -> None:
        order = make_order(payment_status=Order.PaymentStatus.PAID)
        self.line = OrderLine.objects.create(
            order=order,
            variant=ProductVariant.objects.get(product=make_piece("Heron")),
            product_name="Heron",
            quantity=1,
            unit_price=10,
            total_price=10,
        )
        self.invite = ReviewInvite.objects.create(order=order, token="invite")
        self.url = reverse("shop:review", args=["invite"])
        self.fields = {"line": self.line.pk, "rating": 5, "author_name": "Anna V."}

    def test_a_refused_review_keeps_what_was_typed(self) -> None:
        response = self.client.post(
            self.url, {**self.fields, "rating": "", "body": "Lovely"}, headers=FRAGMENT
        )
        self.assertContains(response, "Choose a rating from 1 to 5 stars.")
        self.assertContains(response, "Lovely")
        self.assertFalse(Review.objects.exists())

    def test_a_cleared_name_stays_empty_beside_its_error(self) -> None:
        address = Address.objects.create(first_name="Anna", last_name="Visser")
        Order.objects.update(shipping_address=address)
        self.assertContains(self.client.get(self.url), 'value="Anna V."')
        response = self.client.post(self.url, {**self.fields, "author_name": ""})
        self.assertContains(response, "Enter the name to show.")
        self.assertNotContains(response, 'value="Anna V."')

    def test_a_review_that_is_too_long_says_so(self) -> None:
        response = self.client.post(self.url, {**self.fields, "body": "a" * 2001})
        self.assertContains(response, "at most 2000 characters")
        self.assertFalse(Review.objects.exists())

    def test_a_post_that_no_longer_fits_the_page_goes_back_to_it(self) -> None:
        posts = {
            "unknown line": {**self.fields, "line": self.line.pk + 1},
            "malformed line": {**self.fields, "line": "x"},
        }
        for name, fields in posts.items():
            with self.subTest(name=name):
                self.assertRedirects(self.client.post(self.url, fields), self.url)
                response = self.client.post(self.url, fields, headers=FRAGMENT)
                self.assertEqual(response["HX-Redirect"], self.url)
        ReviewInvite.objects.update(token="replaced")
        self.assertRedirects(self.client.post(self.url, self.fields), self.url)
        response = self.client.post(self.url, self.fields, headers=FRAGMENT)
        self.assertEqual(response["HX-Redirect"], self.url)
        self.assertFalse(Review.objects.exists())
