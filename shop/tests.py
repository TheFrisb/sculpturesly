import json
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from html import unescape
from io import BytesIO
from typing import Any, ClassVar
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from PIL import Image

from accounts.models import Address, User
from cart.models import Cart, CartLine
from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    CollectionProduct,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductType,
    ProductVariant,
    SearchEntry,
)
from catalog.selectors import ProductDetail, get_product_detail
from catalog.services import set_search_words, update_search_vectors
from catalog.testing import (
    add_line,
    keep_in_stock,
    make_category,
    make_collection,
    make_filter,
    make_piece,
    make_pieces,
    sell_out,
)
from common.images import Picture
from common.seo import absolute_url
from common.testing import FRAGMENT, page_settings, png
from content.documents import Node
from content.models import (
    Craft,
    Hero,
    JournalRedirect,
    Post,
    PostIssue,
    PostPhoto,
    Room,
    SelectedPiece,
    Spotlight,
    Topic,
)
from content.services import report_mistake
from content.testing import (
    link,
    make_cutout,
    make_photo,
    make_story,
    make_topic,
    paragraph,
)
from discovery.selectors import Photo, QuickLink, QuickLinks, list_namesakes
from discovery.selectors.season import Season
from discovery.services import count_pages
from mailer.models import OutboundEmail
from notifications.services import notify_daily_summary
from orders.models import Order, OrderLine
from orders.testing import make_order
from reviews.models import Review, ReviewInvite
from reviews.selectors import ProductReviews
from shipping.models import ShippingMethod, ShippingRate
from shipping.selectors import DeliveryDestination
from shipping.session import get_visitor_country
from shop.copy.story import CASTING_STORY
from shop.markup import product_data
from shop.picture_row import IN_VIEW, PictureRow, get_picture_row
from shop.scale import (
    SizeDrawing,
    Stance,
    get_ruler,
    get_size_drawing,
    is_hanging,
    shows_height,
)
from shop.templatetags.shop import headline, unbroken
from shop.views.listing import GRID_TARGET
from suppliers.models import Supplier, SupplierStock

CONTACT_DETAILS = {"name": "Ada", "email": "ada@example.com", "message": "Hello."}


def photo(folder: str, name: str) -> str:
    return f"{folder}/{name * 32}.webp"


statistics_only = override_settings(
    POSTHOG_ENABLED=True,
    POSTHOG_PROJECT_TOKEN="phc_test",
    META_PIXEL_ENABLED=False,
    TIKTOK_PIXEL_ENABLED=False,
    PINTEREST_TAG_ENABLED=False,
)


def about(*pages: Any) -> Node:
    """Return a paragraph with a link to each of the collections."""
    return paragraph(*(link(page.name, "collection", page.pk) for page in pages))


def set_state(post: Post, **state: Any) -> None:
    """Give a public story other dates; without any it is public again."""
    shown = {"published_at": post.published_at, "offline_at": None, "deleted_at": None}
    Post.objects.filter(pk=post.pk).update(**{**shown, **state})


def hide(post: Post) -> Iterator[str]:
    """Hide a story in every way there is, one after the other, and name each."""
    now = timezone.now()
    for name, state in {
        "draft": {"published_at": None},
        "scheduled": {"published_at": now + timedelta(days=1)},
        "offline": {"offline_at": now},
        "deleted": {"deleted_at": now},
    }.items():
        set_state(post, **state)
        yield name
    set_state(post)


def titles(html: str) -> list[str]:
    """Return the titles of the stories in the order in which they stand."""
    found = re.findall(r'class="story-title">\s*<a [^>]*>(.*?)</a>', html, re.DOTALL)
    return [unescape(title) for title in found]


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
        self.assertRegex(
            strip_tags(page.content.decode()), r"Remove\s+Reclining Couple"
        )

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
        self.category = make_category("Bronze")
        self.goblin, self.heron, self.hook = (
            make_piece(
                name, category=self.category, tier=tier, published_at=timezone.now()
            )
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

    def test_a_collection_opens_with_its_pinned_pieces_then_follows_the_tiers(
        self,
    ) -> None:
        collection = make_collection("Picks", [self.category])
        CollectionProduct.objects.create(collection=collection, product=self.hook)
        page = self.client.get(reverse("shop:collection", args=["picks"]))
        self.assertEqual(page.context["sort"], "featured")
        self.assertEqual(
            list(page.context["products"]), [self.hook, self.heron, self.goblin]
        )


@page_settings
class ListPagesTestCase(TestCase):
    """A theme with ten horses in bronze and eight owls in glass, and their pages."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        cls.values = {
            **make_filter("Subject", "Horses", "Owls"),
            **make_filter("Material", "Bronze", "Glass"),
            **make_filter("Style", "Art Deco", "Modern"),
        }
        cls.sculptures = make_category(
            "Sculptures", noun="sculpture", menu_line="Animals and birds"
        )
        cls.animals = make_category("Animals", parent=cls.sculptures)
        cls.birds = make_category("Birds", parent=cls.sculptures)
        for count, name, category, price, size_cm, slugs in (
            (10, "Galloping Horse", cls.animals, 90, 40, "horses bronze art-deco"),
            (8, "Barn Owl", cls.birds, 300, 15, "owls glass modern"),
        ):
            make_pieces(
                count,
                name,
                *(cls.values[slug] for slug in slugs.split()),
                category=category,
                price=price,
                size_cm=size_cm,
                description="A piece for the desk.",
            )
        by_subject, by_material = (
            CollectionGroup.objects.create(
                name=f"By {name}",
                slug=name,
                all_label=f"All {name}s",
                attribute=cls.values[slug].attribute,
            )
            for name, slug in (("subject", "horses"), ("material", "bronze"))
        )
        cls.horses, cls.owls = (
            make_collection(name, [cls.values[name.lower()]], group=by_subject)
            for name in ("Horses", "Owls")
        )
        cls.bronze = make_collection(
            "Bronze", [cls.values["bronze"]], group=by_material, is_in_menu=True
        )
        update_search_vectors(products=Product.objects.all())
        count_pages()

    def open(self, path: str, **headers: str) -> Any:
        """Return the response for path, checked to be a page."""
        page = self.client.get(path, headers=headers)
        self.assertEqual(page.status_code, 200)
        return page

    def html(self, path: str, **headers: str) -> str:
        """Return the page at path as text."""
        return self.open(path, **headers).content.decode()

    def main(self, path: str) -> str:
        """Return what the page at path holds between its header and its footer."""
        return self.html(path).split("<main")[1].split("</main>")[0]

    def links(self, html: str) -> dict[str, str]:
        """Return the opening tag of every link in html, by its address."""
        tags = re.findall(r"<a\s[^>]*>", html)
        found = ((re.search(r'href="([^"]*)"', tag), tag) for tag in tags)
        return {unescape(href[1]): tag for href, tag in found if href}

    def count_queries(self, path: str, **headers: str) -> int:
        """Return how many queries a page needs when it is opened a second time."""
        self.open(path, **headers)
        with CaptureQueriesContext(connection) as queries:
            self.open(path, **headers)
        return len(queries)


class FilterPageTests(ListPagesTestCase):
    path = "/category/sculptures/"

    def filters(self, path: str) -> str:
        return self.html(path).split('id="filters"')[1].split("</form>")[0]

    def test_every_filter_stands_once_in_one_form(self) -> None:
        html = self.html(self.path)
        self.assertCountEqual(
            re.findall(r'id="facet-([a-z]+)"', self.filters(self.path)),
            ["sort", "price", "size", "category", "subject", "material", "style"],
        )
        ids = re.findall(r'\sid="([^"]+)"', html)
        self.assertCountEqual(ids, set(ids))

    def test_a_short_list_offers_only_the_order(self) -> None:
        form = self.filters("/category/birds/")
        self.assertEqual(re.findall(r'id="facet-([a-z]+)"', form), ["sort"])
        self.assertNotIn('id="filters-open"', form)

    def test_a_choice_is_shown_with_the_name_of_its_filter(self) -> None:
        page = self.open(f"{self.path}?subject=horses&material=bronze")
        self.assertEqual(page.context["total"], 10)
        for text in (
            'aria-label="Remove Subject: Horses"',
            'aria-label="Remove Material: Bronze"',
            "Clear all",
            "Show 10 pieces",
        ):
            self.assertContains(page, text)
        links = self.links(page.content.decode())
        self.assertIn(f"{self.path}?material=bronze", links)
        self.assertIn(f"{self.path}?subject=horses", links)

    def test_a_category_and_a_subject_of_one_name_are_told_apart(self) -> None:
        make_pieces(5, "Owl Clock", self.values["owls"], category=self.animals)
        self.birds.name = "Owls"
        self.birds.save()
        page = self.open("/category/?category=birds&subject=owls")
        self.assertEqual(
            [chip["name"] for chip in page.context["chips"]],
            ["Subject: Owls", "Category: Owls"],
        )

    def test_typed_amounts_count_before_a_step(self) -> None:
        for query, total, chip in (
            ("price-from=200&price-to=", 8, "Over €200"),
            ("price=0-100&price-from=&price-to=1,500", 18, "Up to €1,500"),
            ("price-to=60&price-from=95", 10, "€60 to €95"),
            ("price-from=junk&price-to=0", 18, None),
        ):
            with self.subTest(query=query):
                page = self.open(f"{self.path}?{query}")
                self.assertEqual(page.context["total"], total)
                chips = [row["name"] for row in page.context["chips"]]
                self.assertEqual(chips, [chip] if chip else [])
        page = self.open(
            f"{self.path}?price-from=1.500",
            **FRAGMENT,
            **{"HX-Target": "div#listing"},
        )
        self.assertEqual(page["HX-Push-Url"], f"{self.path}?price=1500-")

    def test_sold_out_pieces_follow_under_their_own_heading(self) -> None:
        sold = list(Product.objects.filter(category=self.animals)[:3])
        sell_out(*sold)
        page = self.open(self.path)
        self.assertEqual((page.context["total"], page.context["sold_out"]), (15, 3))
        self.assertContains(page, "15 pieces in stock and 3 sold out")
        before, after = page.content.decode().split('id="sold-out"')
        self.assertEqual(before.count('id="product-'), 15)
        for product in sold:
            self.assertIn(f'id="product-{product.pk}"', after)
        make_pieces(12, "Fox", category=self.animals)
        first = self.open(self.path)
        self.assertContains(first, "Showing 24 of 27 pieces")
        self.assertNotContains(first, 'id="sold-out"')
        rest = self.open(f"{self.path}?page=2", **FRAGMENT, **{"HX-Target": "ul#grid"})
        parts = rest.content.decode().split('id="sold-out"')
        self.assertEqual([part.count('id="product-') for part in parts], [3, 3])

    def test_a_filtered_page_is_not_offered_to_search_engines(self) -> None:
        html = self.html(f"{self.path}?subject=horses")
        plain = f'<link rel="canonical" href="{absolute_url(self.path)}">'
        self.assertIn(plain, html)
        setting = {
            url: tag for url, tag in self.links(html).items() if f"{self.path}?" in url
        }
        self.assertTrue(setting)
        for url, tag in setting.items():
            with self.subTest(url=url):
                self.assertIn('rel="nofollow"', tag)

    def test_few_pieces_lead_to_wider_lists(self) -> None:
        both = f"{self.path}?subject=horses&material=glass"
        none = self.open(both)
        self.assertContains(none, "No piece in stock fits all your filters.")
        self.assertContains(none, "Clear all filters")
        one = self.open(f"{self.path}?price=0-5")
        self.assertContains(one, "No piece in stock fits this filter.")
        self.assertContains(one, "Remove “Up to €5”")
        self.assertNotContains(one, "Clear all filters")
        make_pieces(
            2,
            "Glass Horse",
            self.values["horses"],
            self.values["glass"],
            category=self.animals,
        )
        few = self.open(both)
        self.assertContains(few, "Close to this")
        for page in (none, few):
            with self.subTest(total=page.context["total"]):
                links = self.links(page.content.decode())
                self.assertIn(f"{self.path}?subject=horses", links)
                self.assertIn(f"{self.path}?material=glass", links)

    def test_a_choice_that_no_piece_of_the_page_has_is_named(self) -> None:
        page = self.open("/category/animals/?subject=owls")
        self.assertEqual(page.context["total"], 10)
        self.assertContains(page, "Owls was removed")

    def test_the_pictures_of_a_theme_take_the_filters_and_the_order_along(self) -> None:
        for query, names, along in (
            ("", ["All", "Animals", "Birds"], ""),
            ("?subject=horses&sort=price", ["All", "Animals"], "?subject=horses"),
        ):
            with self.subTest(query=query):
                page = self.open(f"{self.path}{query}")
                pictures = page.context["picture_row"].pictures
                self.assertEqual([picture.name for picture in pictures], names)
                sort = "&sort=price" if along else ""
                tag = self.links(page.content.decode())[
                    f"/category/animals/{along}{sort}"
                ]
                self.assertIn('data-place="picture"', tag)
                self.assertEqual('rel="nofollow"' in tag, bool(along))

    def test_a_picture_that_sets_a_filter_is_a_button_that_is_pressed(self) -> None:
        make_pieces(6, "Hare", category=self.birds)
        self.birds.link_attribute = self.values["owls"].attribute
        self.birds.save()
        make_pieces(6, "Colt", self.values["horses"], category=self.birds)
        row = self.main("/category/birds/?subject=owls").split('id="pictures"')[1]
        links = self.links(row.split("</ul>")[0])
        for url, is_pressed in (
            ("/category/birds/?subject=horses", "false"),
            ("/category/birds/", "true"),
        ):
            with self.subTest(url=url):
                self.assertIn(f'role="button" aria-pressed="{is_pressed}"', links[url])
        both = self.main("/category/birds/?subject=owls&subject=horses")
        links = self.links(both.split('id="pictures"')[1].split("</ul>")[0])
        for left in ("owls", "horses"):
            with self.subTest(left=left):
                tag = links[f"/category/birds/?subject={left}"]
                self.assertIn('aria-pressed="true"', tag)

    def test_htmx_gets_the_list_without_the_page_around_it(self) -> None:
        url = f"{self.path}?subject=horses"
        page = self.open(url, **FRAGMENT, **{"HX-Target": "div#listing"})
        html = page.content.decode()
        self.assertEqual(page["HX-Push-Url"], url)
        self.assertIn('id="filters"', html)
        self.assertEqual(html.count('id="product-'), 10)
        for part in ("<html", 'id="site-menu"', "<footer"):
            self.assertNotIn(part, html)

    def test_the_next_pieces_come_alone(self) -> None:
        make_pieces(10, "Fox", category=self.animals)
        url = f"{self.path}?page=2"
        page = self.open(url, **FRAGMENT, **{"HX-Target": "ul#grid"})
        html = page.content.decode()
        self.assertEqual(page["HX-Replace-Url"], url)
        self.assertEqual(html.count('id="product-'), 4)
        self.assertContains(page, "28 pieces")
        self.assertNotContains(page, 'id="show-more"')
        self.assertNotIn('id="filters"', html)

    @override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_TOKEN="phc_test")
    def test_a_filter_is_reported_with_its_place_and_the_pieces_left(self) -> None:
        for place, reported in (("sheet", "sheet"), ("<b>", ""), ("", "")):
            with self.subTest(place=place):
                page = self.open(
                    f"{self.path}?subject=horses&material=bronze",
                    **FRAGMENT,
                    **{
                        "HX-Target": "div#listing",
                        "HX-Current-URL": f"https://example.com{self.path}"
                        "?material=bronze",
                        "X-List-Place": place,
                    },
                )
                [event] = json.loads(page["HX-Trigger"])["analytics:capture"]["events"]
                self.assertEqual(event["name"], "list_filtered")
                self.assertEqual(
                    event["properties"],
                    {"filter": "subject", "pieces": 10, "place": reported},
                )

    @override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_TOKEN="phc_test")
    def test_nothing_but_a_filter_is_reported(self) -> None:
        for before in ("https://example.com/?utm_source=x&material=bronze", "//[", ""):
            with self.subTest(before=before):
                page = self.open(
                    f"{self.path}?material=bronze&ref=1&sort=price",
                    **FRAGMENT,
                    **{"HX-Target": "div#listing", "HX-Current-URL": before},
                )
                sent = json.loads(page.get("HX-Trigger", "{}"))
                events = sent.get("analytics:capture", {}).get("events", [])
                filters = [event["properties"]["filter"] for event in events]
                self.assertEqual(filters, [] if "bronze" in before else ["material"])


class PictureRowTests(SimpleTestCase):
    def row(self, *names: str, key: str = "", more: int = 0) -> PictureRow:
        picture = Picture(avif="", webp="", jpeg="", src="", smallest="")
        image = Photo(picture=picture, is_styled=True)
        links = [QuickLink(slug="all", name="All", total=90, is_current=True)] + [
            QuickLink(slug=name, name=name, total=9, is_current=False, photo=image)
            for name in names
        ]
        row = get_picture_row(
            links=QuickLinks(label="Animals", links=links, key=key, more=more),
            get_url=lambda link: f"/{link.slug}/",
        )
        assert row is not None
        return row

    def test_a_long_name_has_a_wider_place(self) -> None:
        row = self.row("Dogs", "Candle holders & more", "Lions, tigers & big cats")
        widths = [picture.width for picture in row.pictures]
        self.assertEqual(widths, ["", "", "wide", "widest"])
        self.assertEqual(self.row("Candlesticks").pictures[1].width, "wide")
        self.assertEqual(
            [(picture.url, picture.is_whole) for picture in row.pictures[:2]],
            [("/all/", True), ("/Dogs/", False)],
        )

    def test_the_edge_of_the_window_cuts_through_a_picture(self) -> None:
        for names in (["Dogs"] * 10, ["Dogs", "Candle holders & more"] * 5):
            row = self.row(*names)
            middles, end = [], 0.0
            for picture in row.pictures:
                unit = 1.4 if picture.width else 1.0
                middles.append(round(end + unit / 2, 2))
                end += unit
            for part in row.style.split(";"):
                name, _, in_view = part.removeprefix("--").partition(":")
                with self.subTest(names=names[:2], screen=name):
                    self.assertIn(name, IN_VIEW)
                    self.assertIn(round(float(in_view), 2), middles)

    def test_a_short_row_is_not_cut(self) -> None:
        row = self.row("Dogs", "Cats")
        self.assertIn("--phone:4.5", row.style)
        self.assertFalse(row.is_sliding)

    def test_it_slides_on_a_wide_screen_from_twelve_pictures(self) -> None:
        self.assertFalse(self.row(*["Dogs"] * 10).is_sliding)
        self.assertTrue(self.row(*["Dogs"] * 11).is_sliding)
        self.assertTrue(self.row(*["Dogs"] * 10, key="subject", more=4).is_sliding)

    def test_only_a_row_with_a_key_sets_a_filter(self) -> None:
        self.assertTrue(self.row("Dogs", key="subject").is_filter)
        self.assertFalse(self.row("Dogs").is_filter)
        self.assertTrue(self.row().is_alone)
        self.assertIsNone(get_picture_row(links=None, get_url=str))


class HeadlineTests(SimpleTestCase):
    def test_the_last_part_of_a_name_has_the_accent(self) -> None:
        for name, wanted in (
            ("Mirrors & wall decor", "Mirrors &amp; <em>wall decor.</em>"),
            ("Model cars, bikes & planes", "Model cars, bikes &amp; <em>planes.</em>"),
            ("Dogs", "<em>Dogs.</em>"),
        ):
            with self.subTest(name=name):
                self.assertEqual(headline(Category(name=name)), wanted)
        page = Category(name="Garden", heading="Garden & *fountains.*")
        self.assertEqual(headline(page), "Garden &amp; <em>fountains.</em>")

    def test_a_hyphenated_word_stays_on_one_line(self) -> None:
        self.assertEqual(
            unbroken("Mid-century & <b>"),
            '<span class="whitespace-nowrap">Mid-century</span> &amp; &lt;b&gt;',
        )


class SearchPageTests(ListPagesTestCase):
    def search(self, query: str) -> Any:
        return self.client.get(reverse("shop:search"), {"q": query})

    def test_the_name_of_a_page_opens_it_and_the_page_says_so(self) -> None:
        self.assertRedirects(self.search("horses"), "/collection/horses/?q=horses")
        page = self.open("/collection/horses/?q=horses")
        self.assertContains(page, "You searched for “horses”")
        self.assertNotContains(self.open("/collection/owls/?q=horses"), "You searched")

    def test_the_page_leads_to_more_results_only_when_it_lacks_some(self) -> None:
        sell_out(*Product.objects.filter(category=self.animals)[:2])
        path = "/collection/horses/?q=horses"
        self.assertNotContains(self.open(path), "See all")
        make_piece("Barn Door", category=self.birds, description="It shows two horses.")
        update_search_vectors(products=Product.objects.all())
        self.assertContains(self.open(path), "See all 9 results")

    def test_a_limit_that_nothing_fits_stays_on_the_page(self) -> None:
        page = self.client.get(
            reverse("shop:search"), {"q": "horses under €5"}, follow=True
        )
        self.assertRedirects(page, "/collection/horses/?price=0-5&q=horses")
        self.assertContains(page, "No piece in stock fits this filter.")

    def test_a_limit_that_only_other_pieces_fit_lists_those(self) -> None:
        make_piece("Horse Brush", category=self.birds, price=4)
        sell_out(
            make_piece("Foal", self.values["horses"], category=self.birds, price=3)
        )
        update_search_vectors(products=Product.objects.all())
        for query in ({}, {"all": 1}):
            with self.subTest(query=query):
                page = self.client.get(
                    reverse("shop:search"),
                    {"q": "horses under €5", **query},
                    follow=True,
                )
                self.assertContains(page, "Horse Brush")
                self.assertContains(page, '<p class="filter-total">1 piece</p>')
        self.assertContains(
            self.open("/collection/horses/?price=0-5&q=horses"), "See all"
        )

    def test_a_misspelt_word_is_named_with_the_way_to_the_typed_one(self) -> None:
        self.assertRedirects(self.search("bronse"), "/collection/bronze/?q=bronse")
        html = self.main("/collection/bronze/?q=bronse")
        self.assertIn("bronse", html)
        self.assertIn("/search/?q=bronse&all=1", self.links(html))

    def test_another_meaning_that_sets_a_filter_is_not_followed(self) -> None:
        modern, birds = (
            SearchEntry.objects.create(name=name, category=category)
            for name, category in (
                ("Modern sculptures", self.sculptures),
                ("Night birds", self.birds),
            )
        )
        modern.values.add(self.values["modern"])
        birds.nearest.add(modern)
        set_search_words(entry=birds, words={"en": ["night birds"]})
        for path in ("/category/birds/?q=night+birds", "/search/?q=night+birds&all=1"):
            with self.subTest(path=path):
                html = self.main(path)
                self.assertIn("can also mean", html)
                tag = self.links(html)["/category/sculptures/?style=modern"]
                self.assertIn('rel="nofollow"', tag)

    def test_the_search_field_keeps_the_words_of_the_search(self) -> None:
        for path, words in (
            ("/collection/horses/?q=horses", "horses"),
            ("/search/?q=galloping", "galloping"),
            ("/collection/owls/?q=horses", ""),
            ("/contact/", ""),
        ):
            with self.subTest(path=path):
                panel = self.html(path).split("<dialog data-search")[1]
                self.assertRegex(panel, rf'name="q"\s+value="{words}"')

    def test_other_words_list_the_pieces_that_hold_them(self) -> None:
        page = self.open("/search/?q=galloping")
        self.assertEqual(page.context["total"], 10)
        self.assertContains(page, "Results for “galloping”")
        self.assertContains(page, '<meta name="robots" content="noindex">')

    def test_a_search_without_a_match_leads_on(self) -> None:
        page = self.open("/search/?q=zebra")
        self.assertContains(page, "Nothing matches “zebra”")
        links = self.links(page.content.decode().split("<main")[1].split("</main>")[0])
        for url in ("/category/sculptures/", "/collection/bronze/", "/contact/"):
            with self.subTest(url=url):
                self.assertIn(url, links)

    def test_a_letter_and_a_word_about_an_order_leave_the_search(self) -> None:
        for query, url in (("h", "/category/"), ("refund", "/returns/")):
            with self.subTest(query=query):
                self.assertRedirects(self.search(query), url)

    @override_settings(POSTHOG_ENABLED=True, POSTHOG_PROJECT_TOKEN="phc_test")
    def test_an_answer_is_reported_without_the_typed_words(self) -> None:
        for path, step in (
            ("/search/?q=galloping", "pieces"),
            ("/collection/horses/?q=horses", "page"),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    self.open(path).context["analytics_events"],
                    [
                        {
                            "name": "search_answered",
                            "properties": {"step": step, "pieces": 10, "stories": 0},
                        }
                    ],
                )

    def test_the_panel_suggests_pages_and_pieces(self) -> None:
        links = self.links(self.html("/search/suggestions/?q=hors", **FRAGMENT))
        for url in ("/collection/horses/", "/search/?q=hors&all=1"):
            with self.subTest(url=url):
                self.assertIn(url, links)
        self.assertTrue(any(url.startswith("/product/galloping") for url in links))

    def test_the_panel_says_when_every_piece_is_sold_out(self) -> None:
        horses = Product.objects.filter(category=self.animals)
        path = "/search/suggestions/?q=gallop"
        sell_out(horses[0])
        page = self.open(path, **FRAGMENT)
        self.assertContains(page, "9 results for “gallop”.")
        self.assertContains(page, "All 9 results for “gallop”")
        sell_out(*horses)
        page = self.open(path, **FRAGMENT)
        self.assertContains(page, "Every piece for “gallop” is sold out.")
        self.assertContains(page, "All results for “gallop”")

    def test_the_panel_waits_for_a_second_letter(self) -> None:
        page = self.open("/search/suggestions/?q=h", **FRAGMENT)
        self.assertIsNone(page.context["found"])
        self.assertNotContains(page, "/product/")


class MenuPageTests(ListPagesTestCase):
    def menu(self, path: str) -> str:
        return self.html(path).split('id="site-menu"')[1].split("</nav>")[0]

    def test_it_lists_the_open_pages_under_their_theme(self) -> None:
        make_category("Busts", parent=self.sculptures, is_open=False)
        make_category("Masks", parent=self.sculptures, is_active=False)
        links = self.links(self.menu("/category/"))
        for url in (
            "/category/sculptures/",
            "/category/animals/",
            "/category/birds/",
            "/category/",
            "/collection/bronze/",
            "/collections/subject/",
            "/collection/horses/",
        ):
            with self.subTest(url=url):
                self.assertIn(url, links)
        for url in ("/category/busts/", "/category/masks/"):
            with self.subTest(url=url):
                self.assertNotIn(url, links)

    def test_it_marks_the_page_and_the_theme_of_the_page(self) -> None:
        for path, is_listed in (
            ("/category/animals/", True),
            ("/product/galloping-horse-0/", False),
        ):
            with self.subTest(path=path):
                menu = self.menu(path)
                self.assertEqual(menu.count('aria-current="page"'), int(is_listed))
                self.assertRegex(
                    menu,
                    r'<button[^>]*aria-controls="menu-sculptures"\s+aria-current="true"',
                )
        links = self.links(self.menu("/category/animals/"))
        self.assertIn('aria-current="page"', links["/category/animals/"])

    def test_the_footer_the_empty_cart_and_the_search_panel_lead_to_the_themes(
        self,
    ) -> None:
        html = self.html("/contact/")
        for part in (
            html.split("<footer")[1].split("</footer>")[0],
            html.split("<dialog data-search")[1],
            self.html(reverse("shop:cart"), **FRAGMENT),
        ):
            with self.subTest(part=part[:80]):
                self.assertIn("/category/sculptures/", self.links(part))

    def test_a_link_that_sets_a_filter_is_not_followed(self) -> None:
        gift = make_collection(
            "Gifts with horses", group=self.horses.group, opens_collection=self.horses
        )
        add_line(gift, self.values["horses"], price_below=200)
        suggestions = self.html("/search/suggestions/?q=horse+bro", **FRAGMENT)
        for part in (self.menu("/contact/"), suggestions):
            filtered = [
                tag
                for url, tag in self.links(part).items()
                if "?" in url and not url.startswith("/search/")
            ]
            with self.subTest(part=part[:80]):
                self.assertEqual(len(filtered), 1)
                self.assertIn('rel="nofollow"', filtered[0])

    def test_other_ways_need_a_collection_or_a_group(self) -> None:
        heading = "Other ways to look"
        self.assertIn(heading, self.menu("/contact/"))
        Collection.objects.update(is_open=False)
        self.assertNotIn(heading, self.menu("/contact/"))

    def test_the_collections_of_a_theme_stand_under_a_heading(self) -> None:
        self.horses.listed_in.add(self.sculptures)
        menu = self.menu("/contact/")
        panel = menu.split('id="menu-sculptures"')[1].split("</div></li>")[0]
        self.assertIn("<h3>More sculptures</h3>", panel)
        self.assertIn("/collection/horses/", self.links(panel))

    def test_an_index_page_has_a_panel_with_its_links(self) -> None:
        menu = self.menu("/contact/")
        panel = menu.split('id="menu-group-subject"')[1].split("</div></li>")[0]
        links = self.links(panel)
        self.assertIn("/collections/subject/", links)
        self.assertIn("/collection/horses/", links)
        self.assertIn("/collection/owls/", links)

    def test_the_menu_links_only_to_the_page_of_a_later_group(self) -> None:
        for name in ("room", "style"):
            group = CollectionGroup.objects.create(
                name=f"By {name}", slug=name, sortable_order=5
            )
            make_collection(f"First {name}", [self.values["bronze"]], group=group)
        count_pages()
        menu = self.menu("/contact/")
        self.assertIn('id="menu-group-room"', menu)
        self.assertNotIn('id="menu-group-style"', menu)
        self.assertIn("/collections/style/", self.links(menu))

    def test_the_footer_shows_the_contact_details_once_they_are_set(self) -> None:
        def footer() -> str:
            return self.html("/contact/").split("<footer")[1]

        with self.settings(CONTACT_PHONE="", CONTACT_EMAIL=""):
            links = " ".join(self.links(footer()))
        self.assertNotIn("tel:", links)
        self.assertNotIn("mailto:", links)
        with self.settings(
            CONTACT_PHONE="+359 2 000 0000", CONTACT_EMAIL="hello@example.com"
        ):
            links = self.links(footer())
        self.assertIn("tel:+35920000000", links)
        self.assertIn("mailto:hello@example.com", links)

    def test_the_home_page_leads_to_the_themes_and_counts_the_pieces(self) -> None:
        main = self.main("/")
        self.assertIn("All 18 pieces", unescape(strip_tags(main)))
        sell_out(Product.objects.earliest("pk"))
        self.assertIn("All 17 pieces", unescape(strip_tags(self.main("/"))))
        for url in ("/category/", "/category/sculptures/", "/collection/bronze/"):
            with self.subTest(url=url):
                self.assertIn(url, self.links(main))

    def test_links_outside_the_season_stand_beside_its_choices(self) -> None:
        def lists() -> dict[str, list[str]]:
            found = re.findall(
                r'<ul class="(theme-(?:choices|others))">(.*?)</ul>',
                self.main("/"),
                re.DOTALL,
            )
            return {name: list(self.links(part)) for name, part in found}

        season = Season(lead="For a rider", entries=(), pages=("horses",))
        for pages, expected in (
            (
                season,
                {
                    "theme-choices": ["/collection/horses/"],
                    "theme-others": ["/collection/bronze/"],
                },
            ),
            (
                replace(season, pages=()),
                {"theme-choices": ["/collection/bronze/"]},
            ),
        ):
            with (
                self.subTest(season=pages.pages),
                patch("discovery.selectors.home.get_season", return_value=pages),
            ):
                self.assertEqual(lists(), expected)

    def test_a_sign_up_moves_the_focus_to_its_confirmation(self) -> None:
        for form in ("newsletter-home", "newsletter-footer"):
            with self.subTest(form=form), patch("shop.views.newsletter.subscribe"):
                html = self.client.post(
                    reverse("shop:newsletter"),
                    {"email": "ada@example.com"},
                    headers={**FRAGMENT, "HX-Target": f"form#{form}"},
                ).content.decode()
                status = html.split('<p role="status"')[1].split(">")[0]
                self.assertIn("autofocus", status)
                self.assertIn('tabindex="-1"', status)
                self.assertIn(
                    "Open the link we sent to ada@example.com.", strip_tags(html)
                )

    def test_the_summary_for_assistants_names_the_pages(self) -> None:
        text = self.html("/llms.txt")
        for path in ("/category/sculptures/", "/category/animals/", "/collection/"):
            with self.subTest(path=path):
                self.assertIn(absolute_url(path), text)


class IndexPageTests(ListPagesTestCase):
    def test_it_links_to_the_pages_of_its_group(self) -> None:
        links = self.links(self.main("/collections/subject/"))
        self.assertIn("/collection/horses/", links)
        self.assertIn("/collection/owls/", links)
        self.assertEqual(self.client.get("/collections/weather/").status_code, 404)

    def test_without_pieces_it_has_no_part_for_htmx(self) -> None:
        page = self.open("/collections/subject/?sort=price", **FRAGMENT)
        self.assertEqual(page["HX-Redirect"], "/collections/subject/")
        self.assertEqual(page.content, b"")

    def test_the_sitemap_names_the_pages_that_show_pieces_or_links(self) -> None:
        gifts = CollectionGroup.objects.create(
            name="Gifts", slug="gifts", listed_collection=make_collection("Small gifts")
        )
        make_collection("Gifts with horses", group=gifts, opens_collection=self.horses)
        make_collection("Rare", is_open=False)
        make_collection("Draft", is_published=False)
        text = self.html("/sitemap.xml")
        found = set(re.findall(r"/collections?/[a-z-]+/", text))
        self.assertEqual(
            found,
            {
                "/collection/horses/",
                "/collection/owls/",
                "/collection/bronze/",
                "/collections/subject/",
                "/collections/material/",
                "/collections/gifts/",
            },
        )

    def test_it_can_end_with_a_list_of_pieces(self) -> None:
        gifts = make_collection("Small gifts")
        add_line(gifts, price_below=100)
        CollectionGroup.objects.create(
            name="Gifts", slug="gifts", listed_collection=gifts
        )
        page = self.open("/collections/gifts/")
        self.assertEqual(page.context["total"], 10)
        self.assertContains(page, 'id="filters"')
        self.assertRedirects(
            self.client.get("/collection/small-gifts/"), "/collections/gifts/"
        )


class PieceLinksPageTests(ListPagesTestCase):
    def facts(self, slug: str) -> list[str]:
        """Return the facts about a piece as a visitor reads them."""
        rows = re.findall(
            r"<dd[^>]*>(.*?)</dd>", self.html(f"/product/{slug}/"), re.DOTALL
        )
        return [" ".join(unescape(strip_tags(row)).split()) for row in rows]

    def test_a_fact_leads_to_the_page_of_its_value(self) -> None:
        html = self.main("/product/galloping-horse-0/")
        self.assertRegex(html, r'<a href="/collection/horses/"[^>]*>\s*Horses\s*</a>')
        self.assertRegex(html, r'<a href="/collection/bronze/"[^>]*>\s*Bronze\s*</a>')
        self.assertNotRegex(html, r"<a [^>]*>\s*Art Deco\s*</a>")
        self.assertIn("Art Deco", self.facts("galloping-horse-0"))

    def test_each_value_of_a_fact_keeps_its_name(self) -> None:
        make_piece(
            "Spartan",
            *make_filter("Theme", "Men", "Soldiers & knights", "Cars, bikes").values(),
        )
        self.assertIn("Men · Soldiers & knights · Cars, bikes", self.facts("spartan"))

    def test_a_material_is_not_listed_beside_a_more_exact_one(self) -> None:
        cameo = AttributeValue.objects.create(
            attribute=self.values["glass"].attribute,
            name="Cameo glass",
            slug="cameo-glass",
        )
        make_piece("Moth Vase", self.values["glass"], cameo)
        facts = self.facts("moth-vase")
        self.assertIn("Cameo glass", facts)
        self.assertNotIn("Glass", " ".join(facts))

    def test_the_page_goes_on_with_more_of_the_same(self) -> None:
        html = self.main("/product/galloping-horse-0/")
        more = html.split("More horses")[1]
        self.assertIn("All horses", more)
        self.assertEqual(len(set(re.findall(r"/product/(galloping[^/]*)/", more))), 4)

    def test_a_sold_out_piece_leads_to_pieces_in_stock(self) -> None:
        sold_out = Product.objects.get(slug="galloping-horse-0")
        path = "/product/galloping-horse-0/"
        self.assertNotIn('id="close-heading"', self.main(path))
        sell_out(sold_out)
        html = self.main(path)
        self.assertIn('id="close-heading"', html)
        self.assertIn("/product/galloping-horse-", html)

    def test_a_sold_out_piece_leads_to_pieces_of_its_size_first(self) -> None:
        sold_out = Product.objects.get(slug="galloping-horse-0")
        ProductVariant.objects.update(height_mm=2000)
        alike = Product.objects.get(slug="galloping-horse-3")
        for product, height in ((sold_out, 400), (alike, 450)):
            ProductVariant.objects.filter(product=product).update(height_mm=height)
        sell_out(sold_out)
        close = self.main("/product/galloping-horse-0/").split('id="close-heading"')[1]
        found = re.findall(r"/product/([^/]+)/", close)
        self.assertEqual(found[0], alike.slug)


class SizeDrawingTests(SimpleTestCase):
    def draw(self, height: int, *, hangs: bool = False) -> SizeDrawing:
        """Return the drawing of a piece of this height in millimetres."""
        drawing = get_size_drawing(
            variant=ProductVariant(height_mm=height),
            stance=Stance(aspect=0.5, left=0, top=0, width=100),
            hangs=hangs,
        )
        assert drawing is not None
        return drawing

    def test_a_piece_stands_beside_things_of_about_its_height(self) -> None:
        for height, keys in (
            (210, ["bottle", "mug"]),
            (900, ["chair"]),
            (1930, ["door", "chair"]),
        ):
            with self.subTest(height=height):
                drawing = self.draw(height)
                self.assertEqual([thing.key for thing in drawing.things], keys)
                self.assertEqual(drawing.bottom, 0)
                self.assertEqual(drawing.width, height / 20)

    def test_a_large_piece_for_the_wall_hangs_at_eye_level(self) -> None:
        self.assertEqual(self.draw(600, hangs=True).bottom, 120)
        self.assertEqual(self.draw(600, hangs=True).eye_level, 150)
        self.assertEqual(self.draw(200, hangs=True).bottom, 0)
        self.assertIsNone(self.draw(200, hangs=True).eye_level)

    def test_a_piece_that_lies_flat_shows_no_height(self) -> None:
        for sizes, aspect, expected in (
            ((400, 120, 130), 0.4, True),
            ((45, 111, 188), 0.6, False),
            ((100, 300, 110), 2.8, True),
            ((400, None, None), 0.4, True),
            ((None, 100, 100), 1, False),
        ):
            with self.subTest(sizes=sizes):
                height, width, depth = sizes
                variant = ProductVariant(
                    height_mm=height, width_mm=width, depth_mm=depth
                )
                stance = Stance(aspect=aspect, left=0, top=0, width=100)
                self.assertEqual(shows_height(variant=variant, stance=stance), expected)

    def test_the_ruler_reaches_over_the_piece(self) -> None:
        for height, top, figures in (
            (400, 45, [0, 5, 10, 15, 20, 25, 30, 35, 45]),
            (1930, 200, [0, 50, 100, 150]),
        ):
            with self.subTest(height=height):
                ruler = get_ruler(variant=ProductVariant(height_mm=height))
                assert ruler is not None
                self.assertEqual((ruler.top, ruler.figures), (top, figures))
        self.assertIsNone(get_ruler(variant=ProductVariant()))


@page_settings
class ProductPageTests(TestCase):
    def setUp(self) -> None:
        keep_in_stock()
        self.piece = make_piece("Heron", size_cm=40)
        self.path = reverse("shop:product", args=[self.piece.slug])

    def test_namesakes_need_a_photo_and_stock(self) -> None:
        others = [
            make_piece("Heron", size_cm=size, slug=f"heron-{size}")
            for size in (24, 75, None, 60)
        ]
        ProductImage.objects.bulk_create(
            ProductImage(product=other, image=photo("products", "a"))
            for other in others
        )
        sell_out(others[-1])
        make_piece("Heron", size_cm=90, slug="heron-without-photo")
        found = list_namesakes(detail=get_product_detail(product=self.piece))
        self.assertEqual(
            [row.variant.product.slug for row in found],
            ["heron-24", "heron-75", "heron-None"],
        )

    def test_a_sold_out_variant_is_no_namesake(self) -> None:
        shipped, _ = ProductType.objects.get_or_create(name="S", slug="s")
        other = make_piece("Heron", size_cm=24, slug="heron-24", product_type=shipped)
        ProductImage.objects.create(
            product=other, image=ContentFile(png(), "heron.png")
        )
        small = ProductVariant.objects.get(product=other)
        large = ProductVariant.objects.create(
            product=other,
            sku="large",
            price=Decimal(200),
            height_mm=750,
            weight_grams=2000,
        )
        supplier = Supplier.objects.create(name="Foundry", slug="foundry")
        SupplierStock.objects.create(supplier=supplier, variant=large, quantity=1)
        found = list_namesakes(detail=get_product_detail(product=self.piece))
        self.assertEqual([row.variant for row in found], [large])
        html = self.client.get(self.path).content.decode()
        self.assertIn(f"/product/heron-24/?variant={large.pk}", html)
        self.assertNotIn(f"variant={small.pk}", html)

    def test_a_sold_out_piece_shows_its_namesakes_once(self) -> None:
        other = make_piece("Heron", size_cm=24, slug="heron-24")
        ProductImage.objects.create(
            product=other, image=ContentFile(png(), "heron.png")
        )
        sell_out(self.piece)
        html = self.client.get(self.path).content.decode()
        self.assertEqual(html.count('href="/product/heron-24/"'), 1)

    def test_a_piece_hangs_by_its_kind_unless_it_is_very_tall(self) -> None:
        kind = make_filter("Kind", "Mirrors")["mirrors"]
        for size, expected in ((80, True), (190, False)):
            with self.subTest(size=size):
                mirror = make_piece("Mirror", kind, size_cm=size, slug=f"mirror-{size}")
                detail = get_product_detail(product=mirror)
                self.assertEqual(is_hanging(detail=detail), expected)
        self.assertFalse(is_hanging(detail=get_product_detail(product=self.piece)))

    def test_every_photo_is_a_slide_and_the_cut_out_leads(self) -> None:
        ProductImage.objects.bulk_create(
            ProductImage(
                product=self.piece,
                image=photo("products", name),
                alt=alt,
                is_styled=is_styled,
                sortable_order=order,
            )
            for order, (name, alt, is_styled) in enumerate(
                (("a", "In a hall", True), ("b", "Cut out", False), ("c", "Back", True))
            )
        )
        html = self.client.get(self.path).content.decode()
        self.assertEqual(
            re.findall(r'aria-label="Zoom: ([^"]+)"', html),
            ["Cut out", "In a hall", "Back"],
        )
        self.assertEqual(html.count("data-slider-pick"), 3)

    def add_cut_out(self, size: tuple[int, int]) -> None:
        """Give the piece a white photo of this size with a tall figure on it."""
        image = Image.new("RGB", size, "white")
        width, height = size
        image.paste(
            (40, 30, 20),
            (width * 2 // 5, height // 20, width * 3 // 5, height * 19 // 20),
        )
        content = BytesIO()
        image.save(content, "PNG")
        ProductImage.objects.filter(product=self.piece).delete()
        ProductImage.objects.create(
            product=self.piece,
            image=ContentFile(content.getvalue(), f"heron-{height}.png"),
            alt="Heron",
        )

    def test_a_sharp_cut_out_is_shown_closer_as_well(self) -> None:
        for size, labels in (
            ((2048, 2048), ["Heron", "close view of Heron"]),
            ((800, 800), ["Heron"]),
        ):
            with self.subTest(size=size):
                self.add_cut_out(size)
                html = self.client.get(self.path).content.decode()
                found = re.findall(r'aria-label="Zoom: ([^"]+)"', html)
                self.assertEqual(found, labels)
                self.assertIn('class="slide-height"', html)

    def test_the_page_says_when_the_piece_is_in_the_cart(self) -> None:
        shipped, _ = ProductType.objects.get_or_create(name="S", slug="s")
        Product.objects.filter(pk=self.piece.pk).update(product_type=shipped)
        variant = ProductVariant.objects.get()
        supplier = Supplier.objects.create(name="Foundry", slug="foundry")
        SupplierStock.objects.create(supplier=supplier, variant=variant, quantity=2)
        add = {"variant": variant.pk, "quantity": 1}
        for in_cart, shown, hidden in (
            (0, "Add to cart", "View cart"),
            (1, "Add another", "Add to cart"),
            (2, "In your cart: 2", "Add another"),
        ):
            with self.subTest(in_cart=in_cart):
                response = self.client.get(self.path, headers=FRAGMENT)
                html = " ".join(response.content.decode().split())
                self.assertNotIn("<html", html)
                self.assertIn('id="bar-action"', html)
                self.assertIn(shown, html)
                self.assertNotIn(hidden, html)
                self.client.post(reverse("shop:cart-add"), add)

    def test_a_sold_out_piece_offers_an_alert_and_no_delivery(self) -> None:
        sell_out(self.piece)
        html = self.client.get(self.path).content.decode()
        self.assertIn('href="#stock-alert"', html)
        self.assertNotIn('id="delivery-line"', html)
        self.assertNotIn("Buying for a company", html)

    def test_the_link_for_photos_starts_the_message(self) -> None:
        variant = ProductVariant.objects.get()
        link = f"?subject=piece&amp;piece={variant.pk}&amp;ask=photos"
        self.assertIn(link, self.client.get(self.path).content.decode())
        query = {"subject": "piece", "piece": variant.pk, "ask": "photos"}
        page = self.client.get(reverse("shop:contact"), query).content.decode()
        self.assertIn("more photos of this piece", page)
        del query["piece"]
        page = self.client.get(reverse("shop:contact"), query).content.decode()
        self.assertNotIn("more photos of this piece", page)

    def test_a_country_picked_on_the_page_is_priced_and_remembered(self) -> None:
        shipped = ProductType.objects.create(name="Shipped", slug="shipped")
        self.piece.product_type = shipped
        self.piece.save(update_fields=["product_type"])
        variant = ProductVariant.objects.get()
        supplier = Supplier.objects.create(name="Foundry", slug="foundry")
        stock = SupplierStock.objects.create(
            supplier=supplier, variant=variant, quantity=1
        )
        method = ShippingMethod.objects.create(supplier=supplier, name="Parcel")
        ShippingRate.objects.bulk_create(
            ShippingRate(
                method=method,
                country=country,
                max_weight_grams=30_000,
                cost_price=4,
                price=price,
                min_delivery_days=2,
                max_delivery_days=4,
            )
            for country, price in (("NL", 16), ("FR", 21))
        )
        url = reverse("shop:delivery-country", args=[self.piece.slug])
        data = {"country": "FR", "variant": variant.pk}
        html = self.client.post(url, data, headers=FRAGMENT).content.decode()
        self.assertNotIn("<html", html)
        self.assertRegex(html, r'value="FR"\s+selected')
        self.assertIn("21.00", html)
        request = RequestFactory().get("/")
        request.session = self.client.session
        self.assertEqual(get_visitor_country(request), "FR")
        malta = {**data, "country": "MT"}
        html = self.client.post(url, malta, headers=FRAGMENT).content.decode()
        self.assertRegex(html, r'value="MT"\s+selected')
        self.assertIn("Priced on request", html)
        stock.delete()
        html = self.client.post(url, data, headers=FRAGMENT).content.decode()
        self.assertIn("Insured delivery across the EU", html)
        self.assertNotIn("<select", html)

    def test_a_country_without_htmx_opens_the_page_again(self) -> None:
        url = reverse("shop:delivery-country", args=[self.piece.slug])
        variant = ProductVariant.objects.get()
        response = self.client.post(url, {"country": "FR", "variant": variant.pk})
        self.assertRedirects(response, self.path)
        response = self.client.post(url, {"country": "XX", "variant": variant.pk})
        self.assertRedirects(response, self.path)
        self.assertEqual(self.client.get(url).status_code, 405)


class HomeLinksPageTests(ListPagesTestCase):
    def setUp(self) -> None:
        self.study = make_collection(
            "Study",
            [self.sculptures],
            group=CollectionGroup.objects.create(name="By room", slug="rooms"),
        )

    def picture(self, product: Product) -> None:
        Room.objects.bulk_create(
            [
                Room(
                    title="The desk",
                    product=product,
                    collection=self.study,
                    image=photo("content/room", "a"),
                    pin_left=50,
                    pin_top=50,
                )
            ]
        )

    def test_it_leads_to_the_themes_the_season_and_the_subjects(self) -> None:
        make_category("Lamps", parent=self.sculptures)
        Collection.objects.filter(pk=self.horses.pk).update(home_order=1)
        with patch("django.utils.timezone.localdate", return_value=date(2027, 1, 10)):
            links = self.links(self.main("/"))
        for url in (
            "/category/sculptures/",
            "/collection/bronze/",
            "/category/",
            "/category/lamps/",
            "/collection/horses/",
            "/collections/subject/",
        ):
            with self.subTest(url=url):
                self.assertIn(url, links)

    def test_a_tile_opens_its_page_and_picks_in_place_with_htmx(self) -> None:
        def get_tile(path: str) -> str:
            tag = r'<a [^>]*hx-get="/\?room=study"[^>]*data-pick="study"[^>]*>'
            [tile] = re.findall(tag, self.main(path))
            return tile

        tile = get_tile("/")
        self.assertIn('href="/collection/study/"', tile)
        self.assertIn("data-stands-open", tile)
        self.assertNotIn("aria-current", tile)
        self.assertIn('aria-current="true"', get_tile("/?room=study"))

    def test_a_pick_returns_the_section_and_its_address(self) -> None:
        path = "/?room=study&price=0-100"
        page = self.open(path, **FRAGMENT)
        self.assertEqual(page.headers["HX-Replace-Url"], f"{path}#places")
        html = page.content.decode()
        self.assertNotIn("<main", html)
        self.assertIn("data-folded", html)
        self.assertIn("See all 10 pieces", html)
        links = self.links(html)
        self.assertIn("/collection/study/?price=0-100", links)
        self.assertIn("/product/galloping-horse-0/", links)
        self.assertNotIn("/product/barn-owl-0/", links)
        self.assertRegex(
            html, r'<a role="link" aria-disabled="true"\s+aria-label="Up to €50"'
        )
        whole = self.open(path)
        self.assertNotIn("HX-Replace-Url", whole.headers)
        self.assertIn("See all 10 pieces", whole.content.decode())

    def test_few_pieces_offer_a_wider_budget(self) -> None:
        make_piece("Small Owl", category=self.birds, price=20)
        html = self.main("/?room=study&price=0-50")
        self.assertIn("One piece is", html)
        self.assertIn("Show pieces up to €100", html)
        self.assertNotIn("See all", html.split('id="places"')[1].split("</section>")[0])

    def test_the_photo_of_a_room_leads_to_its_piece_while_listed(self) -> None:
        horse = Product.objects.get(slug="galloping-horse-0")
        self.picture(horse)
        html = self.main("/?room=study")
        self.assertIn(f"/product/{horse.slug}/", self.links(html))
        self.assertIn("data-pictured", html)
        sell_out(horse)
        html = self.main("/?room=study")
        self.assertNotIn("data-pictured", html)
        self.assertIn("Sold out", html)
        Product.objects.filter(pk=horse.pk).update(is_published=False)
        self.assertNotIn(f"/product/{horse.slug}/", self.main("/?room=study"))

    def test_a_shop_without_rooms_offers_the_subjects_alone(self) -> None:
        Collection.objects.filter(pk=self.study.pk).update(is_open=False)
        self.assertNotIn('id="places"', self.main("/"))
        Collection.objects.filter(pk=self.horses.pk).update(home_order=1)
        html = self.main("/")
        self.assertIn('hx-get="/?subject=horses"', html)
        self.assertNotIn("data-picker-tabs", html)


@page_settings
class HighlightPhotoPageTests(TestCase):
    """The lead tile of a theme and the piece in focus, with and without the photo made
    for wide screens."""

    def setUp(self) -> None:
        keep_in_stock()
        self.category = Category.objects.create(name="Garden", slug="garden")
        self.product = make_piece(
            "Fountain", category=self.category, description="A bronze fountain."
        )
        make_pieces(5, "Bench", category=self.category)

    def renditions(self, name: str) -> str:
        return f"CACHE/images/{name.removesuffix('.webp')}/"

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

    def test_a_list_opens_with_its_pieces_and_not_with_a_photo(self) -> None:
        tile, wide = (photo("catalog/category", name) for name in "ab")
        Category.objects.filter(pk=self.category.pk).update(
            image=tile, banner_image=wide
        )
        page = self.client.get(reverse("shop:category", args=["garden"]))
        main = page.content.decode().split("<main")[1].split("</main>")[0]
        for name in (tile, wide):
            self.assertNotIn(self.renditions(name), main)

    def test_lead_tile_shows_the_lead_piece_on_its_photo(self) -> None:
        lead = photo("catalog/category", "d")
        Category.objects.filter(pk=self.category.pk).update(
            lead_product=self.product, lead_image=lead
        )
        page = self.client.get(reverse("shop:category", args=["garden"]))
        before, after = page.content.decode().split('id="lead"')
        self.assertEqual(before.count('id="product-'), 4)
        tile = after.split("</li>")[0]
        self.assertIn(self.renditions(lead), tile)
        self.assertIn("Fountain", tile)

    def test_a_lead_piece_needs_to_be_in_stock_and_on_the_page(self) -> None:
        gone = make_piece("Heron", category=self.category)
        sell_out(gone)
        elsewhere = make_piece("Lamp", category=make_category("Lighting"))
        for lead in (gone, elsewhere):
            with self.subTest(lead=lead.name):
                Category.objects.filter(pk=self.category.pk).update(
                    lead_product=lead, lead_image=photo("catalog/category", "d")
                )
                page = self.client.get(reverse("shop:category", args=["garden"]))
                self.assertNotContains(page, 'id="lead"')
                self.assertContains(page, "Fountain")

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

    def test_a_room_links_to_its_page_only_while_that_is_open(self) -> None:
        link = 'class="btn btn-sm btn-light"'
        self.assertNotIn(link, self.page())
        garden, bronze = make_category("Garden"), make_collection("Bronze")
        self.assertEqual(self.page().count(link), 2)
        Category.objects.filter(pk=garden.pk).update(is_active=False)
        Collection.objects.filter(pk=bronze.pk).update(is_published=False)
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
class CartDrawerTests(TestCase):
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

    def change(self, variant: ProductVariant, quantity: int) -> str:
        line = CartLine.objects.get(variant=variant)
        response = self.client.post(
            reverse("shop:cart-line", args=[line.pk]),
            {"quantity": quantity},
            headers=FRAGMENT,
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def drawer(self, **headers: str) -> str:
        response = self.client.get(
            reverse("shop:cart"), headers={**FRAGMENT, **headers}
        )
        return response.content.decode()

    def status(self, drawer: str) -> str:
        found = re.search(r"<p data-cart-status.*?</p>", drawer, re.DOTALL)
        return " ".join(re.sub(r"<[^>]+>", "", found.group()).split()) if found else ""

    def sell_out(self, variant: ProductVariant, left: int = 0) -> None:
        SupplierStock.objects.filter(variant=variant).update(quantity=left)

    def test_an_added_piece_is_named_in_the_title_and_the_status(self) -> None:
        drawer = self.add(self.heron)
        self.assertIn("Added to your cart", drawer)
        self.assertIn("Standing Heron added to your cart.", self.status(drawer))
        self.assertIn("data-cart-changed", drawer)

    def test_the_button_in_the_header_counts_pieces(self) -> None:
        page = self.client.get("/contact/")
        self.assertContains(page, 'aria-label="Cart, 0 pieces"')
        self.assertNotContains(page, "header-cart-filled")
        added = self.add(self.heron)
        self.assertIn('aria-label="Cart, 1 piece"', added)
        self.assertIn("header-cart-filled", added)
        self.assertIn('aria-label="Cart, 2 pieces"', self.add(self.crane))

    def test_a_removed_piece_keeps_its_place_and_can_be_put_back(self) -> None:
        for variant in (self.heron, self.crane):
            self.add(variant)
        drawer = self.change(self.heron, 0)
        self.assertIn("Standing Heron removed.", self.status(drawer))
        self.assertIn("Put The Standing Heron back", drawer)
        self.assertNotIn("Added to your cart", drawer)
        self.assertLess(
            drawer.index("Dancing Crane"), drawer.index("data-cart-removed")
        )

    def test_a_piece_put_back_takes_its_old_place_and_is_no_new_purchase(self) -> None:
        for variant in (self.heron, self.crane):
            self.add(variant, quantity=2)
        fields = dict(
            re.findall(
                r'name="(variant|quantity|added_at)"\s+value="([^"]+)"',
                self.change(self.heron, 0)
                .split("data-cart-removed")[1]
                .split("</li>")[0],
            )
        )
        with patch("shop.views.cart.track_conversion") as conversion:
            response = self.client.post(
                reverse("shop:cart-restore"), fields, headers=FRAGMENT
            )
        drawer = response.content.decode()
        conversion.assert_not_called()
        self.assertEqual(CartLine.objects.get(variant=self.heron).quantity, 2)
        self.assertIn("Standing Heron put back.", self.status(drawer))
        self.assertNotIn("Added to your cart", drawer)
        self.assertLess(drawer.index("Remove Dancing"), drawer.index("Remove The"))

    def test_a_sold_out_piece_stands_last(self) -> None:
        for variant in (self.crane, self.heron):
            self.add(variant)
        self.sell_out(self.heron)
        drawer = self.drawer()
        self.assertLess(drawer.index("Remove Dancing"), drawer.index("Remove The"))

    def test_the_last_piece_removed_can_be_put_back_from_the_empty_cart(self) -> None:
        self.add(self.heron)
        drawer = self.change(self.heron, 0)
        self.assertIn("Your cart is", drawer)
        self.assertIn("Put The Standing Heron back", drawer)

    def test_a_sold_out_piece_stays_visible_and_out_of_the_total(self) -> None:
        for variant in (self.heron, self.crane):
            self.add(variant)
        self.sell_out(self.heron)
        drawer = self.drawer()
        self.assertIn("Sold out since you added it.", drawer)
        self.assertIn(reverse("shop:cart-continue"), drawer)
        self.assertEqual(CartLine.objects.count(), 2)

    def test_going_on_takes_only_the_sold_out_pieces_out(self) -> None:
        for variant in (self.heron, self.crane):
            self.add(variant)
        self.sell_out(self.heron)
        response = self.client.post(reverse("shop:cart-continue"), {"next": "checkout"})
        self.assertRedirects(
            response, reverse("checkout:checkout"), fetch_redirect_response=False
        )
        self.assertEqual(CartLine.objects.get().variant, self.crane)

    def test_going_on_to_an_unknown_page_is_refused(self) -> None:
        response = self.client.post(
            reverse("shop:cart-continue"), {"next": "https://example.com"}
        )
        self.assertEqual(response.status_code, 400)

    def test_a_piece_with_too_little_stock_holds_the_checkout(self) -> None:
        self.add(self.heron, quantity=3)
        self.sell_out(self.heron, left=2)
        drawer = self.drawer()
        self.assertIn("Change to 2", drawer)
        self.assertIn('aria-disabled="true"', drawer)
        self.assertNotIn("Total with", drawer)

    def test_a_cart_ordered_in_another_tab_says_so(self) -> None:
        ordered = Cart.objects.create()
        Cart.objects.filter(pk=ordered.pk).delete()
        with patch("shop.views.cart.get_or_create_request_cart", return_value=ordered):
            drawer = self.add(self.heron)
        self.assertIn("This cart was already ordered.", drawer)
        self.assertNotIn("Added to your cart", drawer)
        self.assertFalse(CartLine.objects.exists())

    def test_the_drawer_suggests_no_other_piece(self) -> None:
        drawer = self.add(self.heron)
        self.assertNotIn("cart-suggestions-title", drawer)
        self.assertNotIn("Dancing Crane", drawer)


@page_settings
class ContactPageTests(TestCase):
    def checked(self, page: str) -> list[str]:
        radios = re.findall(r'<input type="radio"[^>]*name="subject"[^>]*>', page)
        self.assertEqual(len(radios), 5)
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

    def test_a_question_carries_the_piece_it_was_asked_from(self) -> None:
        heron = make_piece("Standing Heron", description="A bronze piece.")
        variant = heron.variants.get()
        product_page = self.client.get(reverse("shop:product", args=[heron.slug]))
        link = f"{reverse('shop:contact')}?subject=piece&amp;piece={variant.pk}"
        self.assertContains(product_page, link)
        page = self.client.get(unescape(link)).content.decode()
        self.assertEqual(self.checked(page), ["piece"])
        self.assertIn("Your question is about", page)
        self.assertIn(f'name="piece" value="{variant.pk}"', page)
        form, _ = self.send(subject="", piece=str(variant.pk))
        self.assertIn("Your question is about", form)
        form, _ = self.send(subject="piece", piece=str(variant.pk))
        self.assertIn("Message sent", form)
        self.assertNotIn("Your question is about", form)
        email = OutboundEmail.objects.get()
        self.assertIn("Standing Heron (standing-heron)", email.body_text)

    def test_a_piece_that_is_gone_does_not_stop_the_question(self) -> None:
        for piece in ("999999", "x", ""):
            with self.subTest(piece=piece):
                self.client.get(reverse("shop:contact"), {"piece": piece})
        form, _ = self.send(subject="piece", piece="999999")
        self.assertIn("Message sent", form)
        self.assertNotIn("Piece:", OutboundEmail.objects.get().body_text)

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


class PieceQuestionTests(ListPagesTestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        bronze = cls.values["bronze"]
        cls.piece = make_piece(
            "Resting Hound",
            bronze,
            make_filter("Outdoors", "All year")["all-year"],
            size_cm=30,
            description="A hound at rest.",
        )
        cls.craft = Craft.objects.create(
            material=bronze, title="Cast in bronze", care_text="Dust it."
        )
        cls.path = reverse("shop:product", args=[cls.piece.slug])

    def ask(self, fact: str, **values: Any) -> Post:
        fields: dict[str, Any] = {
            "fact": fact,
            "question": f"What about the {fact}?",
            "pages": [self.page_row(self.bronze)],
        }
        return make_story(f"On {fact}", about(self.bronze), **fields | values)

    def place(self, post: Post) -> str:
        """Return the name of the fact or the heading over the question of a story."""
        html = self.main(self.path)
        address = reverse("blog:post", args=[post.slug])
        before, _ = html.split(f'<a href="{address}"')
        names = re.findall(r"<(dt|h2|summary)\b[^>]*>(.*?)</\1>", before, re.DOTALL)
        return " ".join(strip_tags(names[-1][1]).split())

    def test_a_question_stands_beside_the_fact_that_it_explains(self) -> None:
        post = self.ask("size")
        for fact, place in {
            "size": "Size",
            "weight": "Weight",
            "material": "Material",
            "outdoors": "Outdoors",
            "care": "Care",
            "about": "About the piece",
        }.items():
            with self.subTest(fact=fact):
                Post.objects.filter(pk=post.pk).update(fact=fact)
                self.assertRegex(self.place(post), f"^{place}")

    def test_a_question_without_its_fact_stands_under_the_description(self) -> None:
        ProductAttributeValue.objects.filter(product=self.piece).delete()
        self.craft.delete()
        named = paragraph(link("this one", "piece", self.piece.pk))
        post = make_story("On care", named, fact="care", question="How do I clean it?")
        for fact in ("care", "material", "outdoors"):
            with self.subTest(fact=fact):
                Post.objects.filter(pk=post.pk).update(fact=fact)
                self.assertEqual(self.place(post), "About the piece")

    def test_a_link_is_the_question_and_no_card_of_a_story(self) -> None:
        post = self.ask("material")
        html = self.main(self.path)
        tag = self.links(html)[reverse("blog:post", args=[post.slug])]
        self.assertIn(f"{tag}What about the material?</a>", html)
        self.assertNotIn("On material", html)
        self.assertNotIn("the Journal", html)

    def test_a_story_that_readers_cannot_see_leaves_nothing(self) -> None:
        post = self.ask("about")
        for state in hide(post):
            with self.subTest(state=state):
                html = self.main(self.path)
                self.assertNotIn("What about the about?", html)
                self.assertNotIn("/blog/", html)
        self.assertIn("What about the about?", self.main(self.path))

    @statistics_only
    def test_the_view_of_a_piece_names_the_stories_linked_on_it(self) -> None:
        def stories() -> list[int]:
            (event,) = self.open(self.path).context["analytics_events"]
            self.assertEqual(event["name"], "product_viewed")
            return event["properties"]["stories"]

        self.assertEqual(stories(), [])
        posts = [self.ask(fact) for fact in ("size", "weight", "care", "about")]
        self.assertCountEqual(stories(), [post.pk for post in posts[1:]])
        Post.objects.update(offline_at=timezone.now())
        self.assertEqual(stories(), [])

    def test_the_page_asks_no_more_the_more_stories_there_are(self) -> None:
        without = self.count_queries(self.path)
        self.ask("size")
        few = self.count_queries(self.path)
        self.assertLessEqual(few - without, 6)
        for number, fact in enumerate(("weight", "care", "about", "material")):
            extra = make_collection(f"Bronze {number}", [self.values["bronze"]])
            self.ask(fact, pages=[self.page_row(extra), self.page_row(self.horses)])
        self.assertEqual(self.count_queries(self.path), few)

    def page_row(self, page: Any) -> dict[str, Any]:
        flags = {"is_about": True, "is_on_pieces": True}
        return {"kind": "collection", "id": page.pk, **flags}


class ListStoryTests(ListPagesTestCase):
    path = "/collection/horses/"

    def section(self, path: str, **headers: str) -> str:
        """Return the part of a page with the stories, or nothing."""
        _, _, after = self.html(path, **headers).partition('<section id="stories"')
        return after.split("</section>")[0]

    def test_a_page_ends_with_its_three_newest_stories(self) -> None:
        for number in range(4):
            make_story(f"Horse {number}", about(self.horses))
        make_story("Owls only", about(self.owls))
        html = self.main(self.path)
        self.assertEqual(titles(html), ["Horse 3", "Horse 2", "Horse 1"])
        parts = [
            html.index(part)
            for part in ('id="results"', 'id="stories"', 'id="next-pages"')
        ]
        self.assertEqual(parts, sorted(parts))
        section = self.section(self.path)
        self.assertIn("From the Journal", section)
        self.assertIn("Horse 3 in one line.", section)
        self.assertRegex(section, r'class="story-topic">Meaning<')

    def test_a_changed_list_shows_none(self) -> None:
        make_story("Horse", about(self.horses))
        with patch("shop.views.listing.PAGE_SIZE", 4):
            for query, count in {
                "": 1,
                "?sort=featured": 1,
                "?sort=price": 0,
                "?price=200-400": 0,
                "?page=2": 0,
            }.items():
                with self.subTest(query=query):
                    page = self.open(self.path + query)
                    self.assertEqual(len(page.context["stories"]), count)
                    self.assertEqual(len(titles(page.content.decode())), count)

    def test_htmx_brings_them_back_with_the_whole_list(self) -> None:
        make_story("Horse", about(self.horses))
        whole = {**FRAGMENT, "HX-Target": "div#listing"}
        self.assertEqual(titles(self.html(f"{self.path}?sort=price", **whole)), [])
        self.assertEqual(titles(self.html(self.path, **whole)), ["Horse"])
        with patch("shop.views.listing.PAGE_SIZE", 4):
            more = self.html(
                f"{self.path}?page=2", **{**FRAGMENT, "HX-Target": GRID_TARGET}
            )
        self.assertIn("/product/", more)
        self.assertEqual(titles(more), [])

    def test_a_story_that_readers_cannot_see_leaves_nothing(self) -> None:
        post = make_story("Horse", about(self.horses))
        for state in hide(post):
            with self.subTest(state=state):
                html = self.main(self.path)
                self.assertNotIn("From the Journal", html)
                self.assertNotIn("/blog/", html)
        self.assertEqual(titles(self.main(self.path)), ["Horse"])

    def test_a_page_without_its_own_shows_those_of_the_wider_one(self) -> None:
        words = link("sculptures", "category", self.sculptures.pk)
        make_story("Any sculpture", paragraph(words))
        for path in ("/category/sculptures/", "/category/animals/"):
            with self.subTest(path=path):
                self.assertEqual(titles(self.main(path)), ["Any sculpture"])
        words = link("animals", "category", self.animals.pk)
        make_story("Any animal", paragraph(words))
        self.assertEqual(titles(self.main("/category/animals/")), ["Any animal"])
        self.assertEqual(titles(self.main("/category/birds/")), ["Any sculpture"])

    def test_an_index_page_shows_those_of_the_collection_it_lists(self) -> None:
        gifts = make_collection("Small gifts", [self.values["horses"]])
        CollectionGroup.objects.create(
            name="Gifts", slug="gifts", listed_collection=gifts
        )
        make_story("A gift", about(gifts))
        self.assertEqual(titles(self.main("/collections/gifts/")), ["A gift"])
        self.assertEqual(titles(self.main("/collections/subject/")), [])

    def test_each_story_stands_on_the_colour_of_its_topic(self) -> None:
        piece = Product.objects.filter(category=self.animals)[0]
        make_cutout(piece)
        care = make_topic("Care", colour="yellow")
        photo = make_photo(origin=PostPhoto.Origin.SCENE, product=piece)
        shown: dict[str, Any] = {"opening": "photo", "photo": photo.pk}
        shown |= {"photo_alt": "A horse"}
        make_story("Only words", about(self.horses))
        make_story("A photo", about(self.horses), **shown)
        make_story(
            "A piece", about(self.horses), opening="piece", piece=piece.pk, topic=care
        )
        first, second, third = self.section(self.path).split("<article")[1:]
        self.assertIn('class="story story-yellow"', first)
        self.assertIn('class="story-piece"', first)
        self.assertIn("small.webp", first)
        self.assertNotIn("story-mark", first)
        self.assertIn('class="story-print"', second)
        self.assertIn('class="story-mark">AI modified<', second)
        self.assertIn("story-tile-words", third)
        for part in (first, second, third):
            with self.subTest(part=titles(part)):
                self.assertEqual(part.count("<h3"), 1)
                self.assertEqual(part.count("<a "), 1)

    def test_a_list_asks_little_more_and_nothing_when_it_was_changed(self) -> None:
        changed = f"{self.path}?sort=price"
        before = self.count_queries(self.path)
        before_changed = self.count_queries(changed)
        for number in range(4):
            make_story(f"Horse {number}", about(self.horses))
        self.assertLessEqual(self.count_queries(self.path) - before, 3)
        self.assertEqual(self.count_queries(changed), before_changed)


class SearchStoryTests(ListPagesTestCase):
    """The words of a search in stories, on the page of results."""

    def results(self, query: str) -> Any:
        return self.open(f"/search/?q={query}")

    def test_stories_about_the_words_stand_over_the_pieces(self) -> None:
        make_story("Why horses gallop", paragraph("Four feet leave the ground."))
        page = self.results("galloping")
        main = page.content.decode().split("<main")[1].split("</main>")[0]
        self.assertEqual(titles(main), ["Why horses gallop"])
        self.assertLess(main.index('id="stories"'), main.index('id="results"'))
        self.assertIn("Results for “<em>galloping</em>”", main)
        self.assertEqual(page.context["total"], 10)
        filtered = self.open("/search/?q=galloping&price=200-400")
        self.assertTrue(filtered.context["is_filtered"])
        self.assertEqual(titles(filtered.content.decode()), ["Why horses gallop"])
        self.assertEqual(titles(self.html("/search/?q=galloping&page=2")), titles(main))

    def test_stories_keep_their_size_while_a_filter_leaves_no_piece(self) -> None:
        make_story("Why zebras gallop", paragraph("Four feet leave the ground."))
        for query, is_short in {
            "galloping": True,
            "galloping&price=1-2": True,
            "zebras": False,
        }.items():
            with self.subTest(query=query):
                main = self.main(f"/search/?q={query}")
                self.assertEqual(titles(main), ["Why zebras gallop"])
                self.assertEqual("stories-short" in main, is_short)

    def test_a_story_that_only_mentions_them_stands_after_the_pieces(self) -> None:
        make_story("Wax", paragraph("Even a galloping horse is cast in wax."))
        with patch("shop.views.listing.PAGE_SIZE", 4):
            for query, found in {
                "galloping": ["Wax"],
                "galloping&price=200-400": [],
                "galloping&sort=price": [],
                "galloping&page=2": [],
            }.items():
                with self.subTest(query=query):
                    main = self.main(f"/search/?q={query}")
                    self.assertEqual(titles(main), found)
                    if found:
                        parts = ('id="results"', 'id="stories"')
                        first, second = (main.index(part) for part in parts)
                        self.assertLess(first, second)

    def test_the_best_three_are_shown_and_a_title_beats_the_text(self) -> None:
        make_story("Galloping", paragraph("On four feet."))
        for number in range(3):
            make_story(f"Wax {number}", paragraph("A galloping horse in wax."))
        found = titles(self.main("/search/?q=galloping"))
        self.assertEqual(found, ["Galloping", "Wax 2", "Wax 1"])

    def test_a_wrong_correction_is_not_followed(self) -> None:
        address = "/collection/horses/?q=hordes"
        mention = make_story("Wax", paragraph("Hordes of riders."))
        self.assertRedirects(self.client.get("/search/?q=hordes"), address)
        self.assertEqual(titles(self.main("/search/?q=hordes&all=1")), [mention.title])
        about_them = make_story("Hordes on horseback", paragraph("They rode."))
        main = self.main("/search/?q=hordes")
        self.assertEqual(titles(main), [about_them.title, mention.title])
        self.assertIn("Results for “<em>hordes</em>”", main)
        self.assertIn("No piece matches “hordes”.", main)
        self.assertNotIn("These are the results for", main)
        set_state(about_them, offline_at=timezone.now())
        self.assertRedirects(self.client.get("/search/?q=hordes"), address)

    def test_a_right_correction_finds_the_stories_too(self) -> None:
        make_story("Why horses gallop", paragraph("Four feet leave the ground."))
        main = self.main("/search/?q=galopping")
        self.assertEqual(titles(main), ["Why horses gallop"])
        self.assertIn("These are the results for “galloping”", main)

    def test_a_story_about_the_words_comes_before_the_help_page(self) -> None:
        help_url = reverse("shop:questions")
        make_story("Patina", paragraph("Clean it with a brush."))
        self.assertRedirects(self.client.get("/search/?q=clean"), help_url)
        make_story("How to clean a bronze", paragraph("With a brush."))
        main = self.main("/search/?q=clean")
        self.assertEqual(titles(main), ["How to clean a bronze", "Patina"])
        self.assertIn("Need help instead?", main)
        self.assertIn(help_url, self.links(main))

    def test_stories_without_a_piece_say_so(self) -> None:
        make_story("What a zebra means", paragraph("Stripes."))
        page = self.results("zebra")
        main = page.content.decode().split("<main")[1].split("</main>")[0]
        self.assertEqual(page.context["title"], "Results for “zebra”")
        self.assertIn("No piece matches “zebra”.", main)
        self.assertEqual(titles(main), ["What a zebra means"])
        self.assertLess(main.index('id="stories"'), main.index(">Themes</h2>"))
        self.assertIn("Still looking?", main)
        for words in ("Nothing matches", "Looking for advice?"):
            with self.subTest(words=words):
                self.assertNotIn(words, main)

    def test_nothing_found_leads_to_the_journal_while_it_has_a_story(self) -> None:
        post = make_story("Wax", paragraph("Twice a year."))
        main = self.main("/search/?q=zebra")
        self.assertIn("Nothing matches “<em>zebra</em>”.", main)
        self.assertIn("Looking for advice?", main)
        links = self.links(main)
        for address in (reverse("blog:index"), reverse("shop:contact")):
            with self.subTest(address=address):
                self.assertIn(address, links)
        for state in hide(post):
            with self.subTest(state=state):
                main = self.main("/search/?q=zebra")
                self.assertIn("Still looking?", main)
                self.assertNotIn("Looking for advice?", main)
                self.assertNotIn("/blog/", main)

    def test_a_story_that_readers_cannot_see_is_not_found(self) -> None:
        post = make_story("What a zebra means", paragraph("Stripes."))
        for state in hide(post):
            for path in ("/search/?q=zebra", "/search/suggestions/?q=zebra"):
                with self.subTest(state=state, path=path):
                    headers = FRAGMENT if "suggestions" in path else {}
                    self.assertNotIn("What a zebra means", self.html(path, **headers))
        self.assertIn("What a zebra means", self.html("/search/?q=zebra"))

    @statistics_only
    def test_the_answer_counts_the_stories_that_it_shows(self) -> None:
        def reported(path: str) -> dict[str, Any]:
            (event,) = self.open(path).context["analytics_events"]
            self.assertEqual(event["name"], "search_answered")
            return event["properties"]

        make_story("What a zebra means", paragraph("Stripes."))
        for number in range(4):
            make_story(f"Horse {number}", about(self.horses), paragraph("Galloping."))
        for path, step, pieces, stories in (
            ("/search/?q=zebra", "nothing", 0, 1),
            ("/search/?q=galloping", "pieces", 10, 3),
            ("/search/?q=galloping&sort=price", "pieces", 10, 0),
            ("/collection/horses/?q=horses", "page", 10, 3),
            ("/search/?q=giraffe", "nothing", 0, 0),
        ):
            with self.subTest(path=path):
                expected = {"step": step, "pieces": pieces, "stories": stories}
                self.assertEqual(reported(path), expected)

    def test_a_search_asks_no_more_the_more_stories_it_finds(self) -> None:
        panel = "/search/suggestions/?q=galloping"
        places = (
            ("/search/?q=galloping", {}),
            ("/search/?q=galloping&sort=price", {}),
            (panel, FRAGMENT),
        )
        before = [self.count_queries(path, **headers) for path, headers in places]
        make_story("Galloping 0", paragraph("On four feet."))
        one = [self.count_queries(path, **headers) for path, headers in places]
        for (path, _), few, without in zip(places, one, before, strict=True):
            with self.subTest(path=path):
                self.assertLessEqual(few - without, 2)
        for number in range(1, 5):
            make_story(f"Galloping {number}", paragraph("On four feet."))
        more = [self.count_queries(path, **headers) for path, headers in places]
        self.assertEqual(more, one)


class PanelStoryTests(ListPagesTestCase):
    """The words of a search in stories, while they are typed."""

    def panel(self, query: str) -> tuple[str, str]:
        """Return what the panel says to a screen reader, and what it shows."""
        html = self.html(f"/search/suggestions/?q={query}", **FRAGMENT)
        said, _, shown = html.partition("</hx-partial>")
        return unescape(" ".join(strip_tags(said).split())), unescape(shown)

    def test_stories_stand_beside_the_pieces(self) -> None:
        post = make_story("Why horses gallop", paragraph("Four feet."))
        said, shown = self.panel("gallop")
        self.assertEqual(said, "10 pieces and 1 story for “gallop”.")
        self.assertIn("data-search-found", shown)
        self.assertIn(reverse("blog:post", args=[post.slug]), self.links(shown))
        wide, _, narrow = shown.partition(">Pieces</h2>")
        for part, name in ((wide, "max-md:hidden"), (narrow, "md:hidden")):
            with self.subTest(name=name):
                section = part.split(f'<section class="{name}">')[1]
                self.assertIn("From the Journal", section.split("</section>")[0])
        self.assertNotIn("matches", shown)
        make_story("Gallop twice", paragraph("Four feet."))
        said, _ = self.panel("gallop")
        self.assertEqual(said, "10 pieces and 2 stories for “gallop”.")

    def test_the_last_word_may_be_the_beginning_of_one(self) -> None:
        make_story("What a zebra means", paragraph("Stripes."))
        for query in ("ze", "a zeb", "zebra me"):
            with self.subTest(query=query):
                self.assertIn("What a zebra means", self.panel(query)[1])
        self.assertNotIn("What a zebra means", self.panel("zebra x")[1])

    def test_stories_lead_when_no_piece_matches(self) -> None:
        make_story("What a zebra means", paragraph("Stripes."))
        said, shown = self.panel("zebra")
        self.assertEqual(said, "No pieces and 1 story for “zebra”.")
        first, second = shown.index("From the Journal"), shown.index("No piece matches")
        self.assertLess(first, second)
        self.assertEqual(shown.count("From the Journal"), 1)

    def test_stories_with_the_typed_words_lead_over_a_correction(self) -> None:
        make_story("Hordes on horseback", paragraph("They rode."))
        said, shown = self.panel("hordes")
        self.assertEqual(
            said, "No pieces and 1 story for “hordes”. 10 results for “horses”."
        )
        self.assertIn("No piece matches “hordes”.", shown)
        self.assertIn("These are for “horses”.", shown)
        self.assertLess(shown.index("Hordes on"), shown.index("No piece matches"))

    def test_the_help_page_is_named_beside_the_stories(self) -> None:
        make_story("How to clean a bronze", paragraph("With a brush."))
        said, shown = self.panel("clean")
        self.assertEqual(
            said, "No pieces and 1 story for “clean”. Questions & answers."
        )
        self.assertIn(reverse("shop:questions"), self.links(shown))
        self.assertIn("How to clean a bronze", shown)

    def test_without_a_story_the_panel_says_what_it_said_before(self) -> None:
        make_story("Wax", paragraph("Twice a year."))
        for query, words in {
            "gallop": "10 results for “gallop”.",
            "hordes": "10 results for “horses”.",
            "clean": "Questions & answers.",
        }.items():
            with self.subTest(query=query):
                said, shown = self.panel(query)
                self.assertEqual(said, words)
                self.assertNotIn("From the Journal", shown)
                self.assertNotIn("/blog/", shown)
        said, shown = self.panel("zebra")
        self.assertTrue(said.startswith("Nothing matches “zebra”."), said)
        self.assertIn("Nothing matches “zebra”.", shown)

    def test_a_story_shows_its_mark_and_no_name_of_its_picture(self) -> None:
        piece = Product.objects.filter(category=self.animals)[0]
        photo = make_photo(origin=PostPhoto.Origin.GENERATED, product=piece)
        shown: dict[str, Any] = {"opening": "photo", "photo": photo.pk}
        shown |= {"photo_alt": "A zebra"}
        make_story("What a zebra means", paragraph("Stripes."), **shown)
        _, panel = self.panel("zebra")
        story = panel.split("From the Journal")[1].split("</ul>")[0]
        self.assertIn("AI generated", story)
        self.assertIn('alt=""', story)
        self.assertNotIn("A zebra", story)


class NamedStoryTests(ListPagesTestCase):
    """The places in the shop that link to one story each."""

    places: ClassVar[dict[str, str]] = {
        "/": CASTING_STORY,
        "/our-story/": CASTING_STORY,
        "/questions/": "wax-twice-a-year",
    }

    def test_a_place_links_to_its_story_while_that_is_public(self) -> None:
        for path, slug in self.places.items():
            post = make_story(f"Told on {path}", slug=slug)
            address = f'href="{reverse("blog:post", args=[slug])}"'
            words = f"Told on {path}, in the Journal"
            for state in hide(post):
                with self.subTest(path=path, state=state):
                    main = self.main(path)
                    self.assertNotIn(address, main)
                    self.assertNotIn("in the Journal", main)
            with self.subTest(path=path):
                main = self.main(path)
                self.assertEqual(main.count(address), 1)
                self.assertIn(words, " ".join(strip_tags(main).split()))
            Post.objects.filter(pk=post.pk).delete()

    def test_without_its_story_a_place_links_to_none(self) -> None:
        make_story("Patina")
        for path in self.places:
            with self.subTest(path=path):
                main = self.main(path)
                self.assertNotRegex(main, r'href="/blog/[^"]')
                self.assertNotIn("in the Journal", main)

    def test_a_place_follows_a_story_to_its_new_address(self) -> None:
        post = make_story("How a bronze statue is made", slug="how-it-is-made")
        for slug in (CASTING_STORY, "wax-twice-a-year"):
            JournalRedirect.objects.create(old_slug=slug, post=post)
        for path in self.places:
            with self.subTest(path=path):
                self.assertIn("/blog/how-it-is-made/", self.links(self.main(path)))

    def test_a_title_keeps_the_mark_at_its_end(self) -> None:
        post = make_story("How is a bronze made?", slug=CASTING_STORY)
        for title in ("How is a bronze made?", "How a bronze is made."):
            Post.objects.filter(pk=post.pk).update(title=title)
            with self.subTest(title=title):
                words = " ".join(strip_tags(self.main("/our-story/")).split())
                self.assertIn(f"{title} In the Journal", words)


@page_settings
class ContactStoryTests(TestCase):
    """A message to the store about a story."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.post = make_story("How to wax", paragraph("Twice a year."))

    def page(self, **query: Any) -> str:
        response = self.client.get(reverse("shop:contact"), query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode().split("<main")[1].split("</main>")[0]

    def send(self, **fields: Any) -> Any:
        with patch("shop.views.pages.notify_contact_message") as notify:
            response = self.client.post(
                reverse("shop:contact"), {**CONTACT_DETAILS, **fields}, headers=FRAGMENT
            )
        self.assertContains(response, "Message sent")
        self.notified = notify.call_args.kwargs
        return response

    def test_the_form_names_the_story_that_it_was_opened_from(self) -> None:
        page = self.page(subject="story", story=self.post.pk)
        self.assertIn("Your message is about", page)
        self.assertIn(f'name="story" value="{self.post.pk}"', page)
        address = reverse("blog:post", args=[self.post.slug])
        self.assertRegex(page, rf'<a href="{address}"[^>]*>How to wax</a>')
        chosen = re.search(r'<input type="radio"[^>]*value="story"[^>]*>', page)
        self.assertRegex(chosen.group() if chosen else "", r"\schecked\s")
        self.assertIn("A story in the Journal", page)
        self.assertIn("A mistake, a source, a question", page)
        self.assertNotIn("AI ", page)

    def test_a_picture_made_with_ai_says_so(self) -> None:
        piece = make_piece("Standing Heron")
        photo = make_photo(origin=PostPhoto.Origin.SCENE, product=piece)
        shown: dict[str, Any] = {"opening": "photo", "photo": photo.pk}
        post = make_story("A room", paragraph("Seen."), photo_alt="A hall", **shown)
        self.assertIn(">AI modified<", self.page(subject="story", story=post.pk))

    def test_a_story_that_readers_cannot_see_is_not_named(self) -> None:
        for state in hide(self.post):
            with self.subTest(state=state):
                page = self.page(subject="story", story=self.post.pk)
                self.assertNotIn("Your message is about", page)
                self.assertNotIn("How to wax", page)
        for story in ("999999", "x", "", "-1", "0", "9" * 40):
            with self.subTest(story=story):
                page = self.page(subject="story", story=story)
                self.assertNotIn("Your message is about", page)

    def test_a_message_names_the_story_and_asks_for_a_look_at_it(self) -> None:
        response = self.send(subject="story", story=self.post.pk)
        self.assertNotContains(response, "Your message is about")
        email = OutboundEmail.objects.get()
        self.assertEqual(email.subject, "A story in the Journal: message from Ada")
        address = absolute_url(reverse("blog:post", args=[self.post.slug]))
        self.assertIn(f"Story: How to wax, {address}\n", email.body_text)
        self.assertIn(address, email.body_html)
        issue = PostIssue.objects.get()
        self.assertEqual((issue.post, issue.kind), (self.post, PostIssue.Kind.REPORT))
        self.assertIsNone(issue.settled_at)
        self.assertNotIn("Hello.", issue.text)
        self.assertEqual(self.notified["subject"], "A story in the Journal")
        self.assertNotIn("How to wax", str(self.notified))

    def test_a_refused_message_keeps_the_story(self) -> None:
        response = self.client.post(
            reverse("shop:contact"),
            {**CONTACT_DETAILS, "message": "", "subject": "story"}
            | {"story": self.post.pk},
            headers=FRAGMENT,
        )
        self.assertContains(response, "Your message is about")
        self.assertContains(response, f'name="story" value="{self.post.pk}"')
        self.assertFalse(PostIssue.objects.exists())

    def test_a_message_about_a_hidden_or_wrong_story_arrives_without_it(self) -> None:
        set_state(self.post, offline_at=timezone.now())
        for story in (str(self.post.pk), "999999", ""):
            with self.subTest(story=story):
                self.send(subject="story", story=story)
                email = OutboundEmail.objects.latest("pk")
                self.assertNotIn("Story:", email.body_text)
                self.assertNotIn("How to wax", email.body_text + email.body_html)
        self.assertEqual(OutboundEmail.objects.count(), 3)
        self.assertFalse(PostIssue.objects.exists())

    def test_another_subject_carries_the_story_and_asks_for_no_look(self) -> None:
        self.send(subject="delivery", story=self.post.pk)
        self.assertIn("Story: How to wax", OutboundEmail.objects.get().body_text)
        self.assertFalse(PostIssue.objects.exists())

    @statistics_only
    def test_the_statistics_get_the_subject_only(self) -> None:
        response = self.send(subject="story", story=self.post.pk)
        sent = json.loads(response["HX-Trigger"])["analytics:capture"]["events"]
        self.assertEqual(
            sent, [{"name": "contact_message_sent", "properties": {"subject": "story"}}]
        )


@page_settings
@statistics_only
class NewsletterPlacementTests(TestCase):
    """Where the form stood that a visitor signed up with."""

    def placement(self, address: str, form: str = "newsletter-footer") -> str:
        with patch("shop.views.newsletter.subscribe"):
            response = self.client.post(
                reverse("shop:newsletter"),
                {"email": "ada@example.com"},
                headers={
                    **FRAGMENT,
                    "HX-Target": f"form#{form}",
                    "HX-Current-URL": address,
                },
            )
        (event,) = json.loads(response["HX-Trigger"])["analytics:capture"]["events"]
        self.assertEqual(event["name"], "newsletter_subscribed")
        self.assertEqual(list(event["properties"]), ["placement"])
        return event["properties"]["placement"]

    def test_a_page_of_the_journal_counts_for_the_journal(self) -> None:
        for path, placement in {
            "/blog/": "journal",
            "/blog/topic/care/": "journal",
            "/blog/how-we-write/": "journal",
            "/blog/how-to-wax/": "story",
            "/blog/how-to-wax/?utm_source=x#sources": "story",
            "/our-story/": "footer",
            "/no-such-page/": "footer",
        }.items():
            with self.subTest(path=path):
                self.assertEqual(self.placement(f"https://shop.test{path}"), placement)

    def test_another_page_and_a_missing_address_count_as_the_form(self) -> None:
        for address in ("", "//[", "https://shop.test"):
            with self.subTest(address=address):
                self.assertEqual(self.placement(address), "footer")
        home = self.placement("https://shop.test/", form="newsletter-home")
        self.assertEqual(home, "home")


@page_settings
class JournalPageTests(TestCase):
    """What the shop says of the Journal in its own texts and in the sitemap."""

    def test_the_sitemap_lists_how_the_journal_is_written(self) -> None:
        page = self.client.get("/sitemap.xml").content.decode()
        self.assertEqual(page.count(absolute_url(reverse("blog:how"))), 1)

    @statistics_only
    def test_each_text_on_statistics_names_the_stories_that_are_read(self) -> None:
        for name, words in {
            "shop:privacy": "what you click and whether you read a story to its end",
            "shop:cookies": "what you click and whether you read a story to its end",
            "shop:contact": "we still count pages, clicks and stories read to the end",
        }.items():
            with self.subTest(name=name):
                page = self.client.get(reverse(name)).content.decode()
                self.assertIn(words, " ".join(strip_tags(page).split()))


@page_settings
class MorningMessageTests(TestCase):
    """The line about the Journal in the message of every morning."""

    def message(self) -> str:
        with (
            override_settings(DISCORD_WEBHOOK_URL="https://example.com"),
            patch("notifications.services.summary.send_embed") as send_embed,
        ):
            notify_daily_summary(day=timezone.localdate())
        return send_embed.call_args.kwargs["description"]

    def test_it_counts_the_public_stories_that_need_a_look(self) -> None:
        wax, patina = (make_story(title) for title in ("Wax", "Patina"))
        self.assertEqual(self.message(), "Nothing waits for you.")
        report_mistake(post=wax)
        PostIssue.objects.create(post=wax, kind=PostIssue.Kind.FACTS, text="Old.")
        self.assertIn("[1 public story needs a look](", self.message())
        report_mistake(post=patina)
        message = self.message()
        self.assertIn("[2 public stories need a look](", message)
        address = f"{reverse('admin:content_post_changelist')}?state=look"
        self.assertIn(absolute_url(address), message)

    def test_a_hidden_story_and_a_settled_issue_wait_for_nobody(self) -> None:
        post = make_story("Wax")
        report_mistake(post=post)
        for state in hide(post):
            with self.subTest(state=state):
                self.assertEqual(self.message(), "Nothing waits for you.")
        self.assertIn("1 public story needs a look", self.message())
        PostIssue.objects.update(settled_at=timezone.now())
        self.assertEqual(self.message(), "Nothing waits for you.")

    def test_its_link_opens_the_list_of_those_stories(self) -> None:
        wax, _ = (make_story(title) for title in ("Wax", "Patina"))
        report_mistake(post=wax)
        staff = User.objects.create_superuser("staff", "staff@example.com", "x")
        self.client.force_login(staff)
        address = reverse("admin:content_post_changelist")
        page = self.client.get(address, {"state": "look"})
        self.assertContains(page, "Wax")
        self.assertNotContains(page, "Patina")
