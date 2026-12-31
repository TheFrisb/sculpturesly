import json
from collections import defaultdict
from copy import deepcopy
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import StringIO
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from unittest import mock

from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.models import F
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import User
from catalog.exceptions import (
    CollectionCycleError,
    CollectionTargetError,
    EmptyCollectionLineError,
)
from catalog.management.commands.seed_catalog import STRUCTURE
from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    CollectionLine,
    CollectionProduct,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductVariant,
    SearchEntry,
)
from catalog.selectors import (
    get_active_category_path,
    get_product_detail,
    list_products,
)
from catalog.services import set_search_words, update_search_vectors
from catalog.testing import (
    add_line,
    give,
    keep_in_stock,
    make_category,
    make_collection,
    make_filter,
    make_piece,
    make_pieces,
    make_product,
    sell_out,
)
from common.search import search_key, text_query
from common.testing import page_settings, png
from content.documents import Mentions, empty_story, get_mentions
from content.models import Post, PostIssue, Room
from content.selectors import get_working_copy, list_posts
from content.services import confirm_story, publish_story, report_mistake, save_draft
from content.testing import (
    heading,
    link,
    make_cutout,
    make_photo,
    make_story,
    make_topic,
    paragraph,
    put_offline,
)
from discovery.management.commands.seed_collections import COLLECTIONS
from discovery.management.commands.seed_search_words import ENTRIES, OTHER_KEYS
from discovery.selectors import (
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    PieceState,
    ProductList,
    SearchStep,
    count_reach,
    filter_products,
    find_targets,
    get_collection_product_ids,
    get_first_categories,
    get_home_links,
    get_menu,
    get_next_pages,
    get_page_list,
    get_page_url,
    get_picker,
    get_piece_links,
    get_piece_row,
    get_product_list,
    get_quick_links,
    get_story_pages,
    get_story_parts,
    get_whole_subject,
    list_collection_products,
    list_crowd,
    list_group_sections,
    list_nearest_products,
    list_next_stories,
    list_page_keys,
    list_page_products,
    list_page_stories,
    list_parent_pages,
    list_piece_stories,
    list_story_cards,
    list_subjects,
    read_search,
    suggest,
)
from discovery.selectors.measures import read_measures
from discovery.selectors.pages import get_piece_traits, holds_piece
from discovery.selectors.ranges import (
    Span,
    list_price_spans,
    list_size_spans,
    read_typed,
)
from discovery.selectors.season import SEASONS, get_season
from discovery.services import (
    check_stories,
    count_pages,
    prepare_crowds,
    prepare_rows,
)
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier

SMALL_COLLECTIONS: dict[str, Any] = {
    "groups": [
        {"slug": "by-subject", "name": "By subject", "filter": "subject"},
        {"slug": "gifts", "name": "Gifts", "lists": "small-gifts"},
    ],
    "collections": [
        {
            "slug": "horses",
            "name": "Horses",
            "group": "by-subject",
            "listed_in": ["sculptures"],
            "pinned": ["pony", "no-such-piece"],
            "lines": [{"subject": ["horses"]}],
        },
        {
            "slug": "small-gifts",
            "name": "Small gifts",
            "in_menu": True,
            "lines": [
                {
                    "category": ["sculptures"],
                    "price_eur": {"from": 20, "below": 200},
                    "size_cm": {"below": 30},
                    "in_stock": True,
                    "parcel": True,
                }
            ],
        },
        {
            "slug": "gifts-with-horses",
            "name": "Gifts with horses",
            "group": "gifts",
            "opens_collection": "horses",
            "lines": [{"subject": ["horses"], "price_eur": {"below": 200}}],
        },
    ],
    "left_out": ["hidden"],
}


SMALL_ENTRIES = {
    "entries": [
        {
            "name": "Sculptures",
            "category": "sculptures",
            "words": {"en": ["statue"], "de": ["Skulptur"]},
        },
        {"name": "Horses", "subject": ["horses"], "words": {"en": ["pony"]}},
        {
            "name": "Portraits",
            "nearest": ["Sculptures"],
            "words": {"en": ["portrait"]},
        },
    ]
}


def allow_parcels() -> None:
    """Add a delivery price for the weight that make_piece gives."""
    supplier = Supplier.objects.create(name="Foundry", slug="foundry")
    ShippingRate.objects.create(
        method=ShippingMethod.objects.create(supplier=supplier, name="Parcel"),
        country="NL",
        max_weight_grams=1000,
        cost_price=4,
        price=5,
        min_delivery_days=2,
        max_delivery_days=4,
    )


def make_cover(*, product: Product) -> ProductImage:
    """Return a stored cut-out of product."""
    return ProductImage.objects.create(
        product=product, image=ContentFile(png(), name="cover.png")
    )


class ProductListTests(TestCase):
    """Fifteen pieces: nine in bronze for a terrace, six in glass for indoors."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        cls.values = make_filter("Material", "Glass", "Bronze")
        cls.values |= make_filter("Placement", "Terrace", "Indoors")
        bronze, terrace = cls.values["bronze"], cls.values["terrace"]
        glass, indoors = cls.values["glass"], cls.values["indoors"]
        cls.herons = make_pieces(9, "Heron", bronze, terrace, price=150, size_cm=90)
        cls.vases = make_pieces(6, "Vase", glass, indoors, price=40, size_cm=30)
        give(indoors, cls.herons[0])

    def listing(self, products: Any = None, **selected: list[str]) -> ProductList:
        return get_product_list(
            products=list_products() if products is None else products,
            selected=selected,
        )

    def counts(
        self, products: Any = None, **selected: list[str]
    ) -> dict[str, dict[str, int]]:
        return {
            facet.key: {option.value: option.count for option in facet.options}
            for facet in self.listing(products, **selected).facets
        }

    def add_style(self, **products: list[Product]) -> None:
        values = make_filter("Style", *products)
        for slug, pieces in products.items():
            give(values[slug], *pieces)

    def test_a_piece_with_two_placements_is_found_under_each(self) -> None:
        for slug, found in (
            ("terrace", {*self.herons}),
            ("indoors", {self.herons[0], *self.vases}),
        ):
            with self.subTest(placement=slug):
                listing = self.listing(placement=[slug])
                self.assertEqual(set(listing.products), found)
                self.assertEqual(listing.total, len(found))

    def test_a_count_is_what_choosing_the_option_shows(self) -> None:
        self.add_style(deco=self.herons[:4], classical=self.vases[:3])
        for before in ({}, {"material": ["bronze"]}, {"placement": ["indoors"]}):
            for facet in self.listing(**before).facets:
                for option in filter(lambda row: row.value, facet.options):
                    chosen = {**before, facet.key: [option.value]}
                    with self.subTest(chosen=chosen):
                        found = filter_products(
                            products=list_products(), selected=chosen
                        )
                        self.assertEqual(found.count(), option.count)
                        self.assertEqual(
                            set(self.listing(**chosen).products), set(found)
                        )

    def test_an_option_that_would_show_nothing_stays_with_a_zero(self) -> None:
        counts = self.counts(placement=["terrace"])
        self.assertEqual(counts["material"], {"bronze": 9, "glass": 0})
        self.assertEqual(counts["placement"], {"terrace": 9, "indoors": 7})

    def test_a_filter_that_a_choice_empties_keeps_its_place(self) -> None:
        self.add_style(deco=self.herons[:3], classical=self.herons[3:6])
        offered = ["price", "size", "material", "style", "placement"]
        self.assertEqual(list(self.counts()), offered)
        counts = self.counts(material=["glass"])
        self.assertEqual(list(counts), offered)
        self.assertEqual(counts["style"], {"deco": 0, "classical": 0})

    def test_a_selected_option_stays_while_it_shows_nothing(self) -> None:
        counts = self.counts(material=["glass"], placement=["terrace"])
        self.assertEqual(counts["material"], {"bronze": 9, "glass": 0})

    def test_the_most_used_values_come_first_and_ranges_keep_their_order(self) -> None:
        self.assertEqual(
            {key: list(options.items()) for key, options in self.counts().items()},
            {
                "price": [("", 15), ("0-50", 6), ("50-", 9)],
                "size": [("0-50", 6), ("80-", 9)],
                "material": [("bronze", 9), ("glass", 6)],
                "placement": [("terrace", 9), ("indoors", 7)],
            },
        )
        prices, sizes, *_ = self.listing().facets
        self.assertEqual(
            [option.label for option in prices.options],
            ["Any price", "Up to €50", "Over €50"],
        )
        self.assertEqual(
            [option.name for option in sizes.options],
            ["Size up to 50 cm", "Size 80 cm or more"],
        )

    def test_a_price_is_one_choice_and_a_cap_includes_itself(self) -> None:
        listing = self.listing(price=["0-50", "0-100"])
        self.assertEqual(listing.selected, {"price": ["0-100"]})
        self.assertTrue(listing.facets[0].is_single)
        make_piece("Exactly", price=100)
        self.assertEqual(self.listing(price=["0-100"]).total, 7)
        make_piece("Above", price=101)
        self.assertEqual(self.listing(price=["0-100"]).total, 7)

    def test_a_page_of_fewer_than_fifteen_pieces_offers_no_filter(self) -> None:
        fewer = list_products().exclude(pk=self.herons[1].pk)
        self.assertEqual(self.counts(fewer), {})

    def test_a_range_that_is_no_option_stands_in_the_fields(self) -> None:
        price = self.facet("price", price=["100-160"])
        own: Any = price.own
        fields: Any = price.fields
        self.assertEqual((own.label, own.count), ("€100 to €160", 9))
        self.assertEqual((fields.low, fields.high), ("100", "160"))
        self.assertEqual((fields.lowest, fields.highest), (40, 150))
        self.assertFalse(any(option.is_selected for option in price.options))
        chosen = self.facet("price", price=["0-50"])
        self.assertIsNone(chosen.own)
        self.assertEqual((chosen.summary, chosen.fields.low), ("Up to €50", ""))

    def test_the_highest_price_takes_in_its_cents(self) -> None:
        dearest = make_piece("Dearest")
        ProductVariant.objects.filter(product=dearest).update(price=Decimal("160.50"))
        fields: Any = self.facet("price").fields
        self.assertEqual((fields.lowest, fields.highest), (40, 161))

    def test_a_typed_range_stays_while_every_piece_has_it(self) -> None:
        for typed, selected in (((), {}), (("price",), {"price": ["0-900"]})):
            with self.subTest(typed=typed):
                listing = get_product_list(
                    products=list_products(),
                    selected={"price": ["0-900"]},
                    typed=typed,
                )
                self.assertEqual((listing.total, listing.selected), (15, selected))

    def test_a_filter_needs_a_value_on_a_quarter_of_the_pieces(self) -> None:
        self.add_style(deco=self.herons[:3], classical=self.herons[:3])
        self.assertNotIn("style", self.counts())
        give(AttributeValue.objects.get(slug="deco"), self.herons[4])
        self.assertEqual(self.counts()["style"], {"deco": 4, "classical": 3})

    def test_a_filter_needs_two_values_with_three_pieces_each(self) -> None:
        self.add_style(deco=self.herons, classical=self.vases[:2])
        self.assertNotIn("style", self.counts())
        give(AttributeValue.objects.get(slug="classical"), self.vases[2])
        self.assertEqual(self.counts()["style"], {"deco": 9, "classical": 3})

    def test_an_attribute_called_size_has_no_say_in_the_size_filter(self) -> None:
        give(make_filter("Size", "Small")["small"], self.vases[0])
        self.assertEqual(self.counts()["size"], {"0-50": 6, "80-": 9})

    def test_a_value_that_nearly_every_piece_has_is_left_out(self) -> None:
        self.add_style(
            brown=[*self.herons, *self.vases[2:]],
            green=self.herons[:4],
            gold=self.vases[:3],
        )
        self.assertEqual(self.counts()["style"], {"brown": 13, "green": 4, "gold": 3})
        give(AttributeValue.objects.get(slug="brown"), self.vases[1])
        self.assertEqual(self.counts()["style"], {"green": 4, "gold": 3})
        self.assertEqual(
            self.counts(style=["brown"])["style"], {"brown": 14, "green": 4, "gold": 3}
        )

    def test_a_filter_that_is_set_stays_where_it_is_not_offered(self) -> None:
        fewer = list_products().exclude(pk=self.herons[1].pk)
        self.assertEqual(
            self.counts(fewer, material=["glass"]),
            {"material": {"bronze": 8, "glass": 6}},
        )
        self.assertEqual(self.counts(fewer, material=["wood"], glaze=["matt"]), {})

    def test_a_choice_that_no_piece_of_the_page_has_is_named_and_left_out(self) -> None:
        bronzes = list_products().filter(pk__in=[row.pk for row in self.herons])
        listing = self.listing(bronzes, material=["glass"], placement=["indoors"])
        self.assertEqual(listing.removed, ["Glass"])
        self.assertEqual(listing.selected, {"placement": ["indoors"]})
        self.assertEqual(list(listing.products), self.herons[:1])

    def test_a_list_that_is_not_counted_has_the_same_pieces(self) -> None:
        for selected in (
            {},
            {"material": ["bronze"], "price": ["0-50", "0-100"]},
            {"size": ["30-50", "50-80"], "placement": ["indoors"]},
            {"price": ["abc"], "size": ["x-y"], "colour": ["no-such"]},
        ):
            with self.subTest(selected=selected):
                counted, quick = (
                    get_product_list(
                        products=list_products(), selected=selected, is_counted=answer
                    )
                    for answer in (True, False)
                )
                self.assertEqual(
                    (set(quick.products), quick.total, quick.sold_out, quick.selected),
                    (
                        set(counted.products),
                        counted.total,
                        counted.sold_out,
                        counted.selected,
                    ),
                )
                self.assertEqual((quick.facets, quick.pieces), ([], []))

    def test_sold_out_pieces_are_counted_apart(self) -> None:
        sell_out(*self.herons[:2])
        listing = self.listing(material=["bronze"])
        self.assertEqual((listing.total, listing.sold_out), (7, 2))
        self.assertEqual(set(listing.products), {*self.herons})
        self.assertEqual(self.counts()["material"], {"bronze": 7, "glass": 6})
        self.assertEqual(self.listing(stock=["in"]).selected, {})

    def test_few_pieces_come_with_the_lists_that_one_filter_less_opens(self) -> None:
        self.assertEqual(self.listing(material=["bronze"]).wider, [])
        self.assertEqual(self.listing(material=["glass"]).total, 6)
        self.assertEqual(self.listing(material=["glass"]).wider, [])
        listing = self.listing(material=["bronze"], placement=["indoors"], size=["80-"])
        self.assertEqual(listing.total, 1)
        self.assertEqual(
            [(row.removed, row.total, row.selected) for row in listing.wider],
            [(["Indoors"], 9, {"size": ["80-"], "material": ["bronze"]})],
        )

    def test_a_list_of_nothing_names_every_way_out(self) -> None:
        for selected, ways in (
            (
                {"price": ["0-50"], "material": ["bronze"]},
                [(["Bronze"], 6), (["Up to €50"], 9)],
            ),
            ({"price": ["60-70"]}, [(["€60 to €70"], 15)]),
        ):
            with self.subTest(selected=selected):
                listing = self.listing(**selected)
                self.assertEqual(listing.total, 0)
                self.assertEqual(
                    [(row.removed, row.total) for row in listing.wider], ways
                )

    def test_long_filters_show_eight_options_at_first(self) -> None:
        names = [f"Animal {n}" for n in range(10)]
        values = make_filter("Subject", *names, "Other animals")
        for value in values.values():
            give(value, *self.herons[:5])
        give(values["other-animals"], *self.vases)
        facet = self.facet("subject")
        first = [option.label for option in facet.options if option.is_first]
        self.assertEqual(first, names[:8])
        self.assertEqual(facet.all_label, "Show all 11 subjects")
        self.assertEqual(facet.options[-1].label, "Other animals")
        facet = self.facet("subject", material=["glass"], subject=["animal-9"])
        first = [option.label for option in facet.options if option.is_first]
        self.assertEqual(first, ["Animal 9", "Other animals"])
        ProductAttributeValue.objects.filter(value=values["animal-0"]).delete()
        facet = self.facet("subject")
        self.assertTrue(all(option.is_first for option in facet.options))
        self.assertEqual(facet.all_label, "")

    def test_a_piece_counts_with_the_centimetres_on_its_card(self) -> None:
        variants = ProductVariant.objects.filter(product=self.vases[0])
        for size_mm, is_found in ((195, True), (204, True), (205, True), (206, False)):
            with self.subTest(size_mm=size_mm):
                variants.update(height_mm=size_mm)
                for listing in (
                    self.listing(size=["15-20"]),
                    get_product_list(
                        products=list_products(),
                        selected={"size": ["15-20"]},
                        is_counted=False,
                    ),
                ):
                    self.assertEqual(listing.total, int(is_found))

    def facet(self, key: str, **selected: list[str]) -> Any:
        facets = self.listing(**selected).facets
        return next(facet for facet in facets if facet.key == key)


class RangeTests(SimpleTestCase):
    def test_amounts_are_read_as_people_write_them(self) -> None:
        for low, high, option in (
            ("", "", ""),
            ("abc", "0", ""),
            ("200", "", "200-"),
            ("", "300", "0-300"),
            ("300", "200", "200-300"),
            ("1,500", "2.000", "1500-2000"),
            ("€ 1 500", "", "1500-"),
            ("99.50", "120,90", "99-121"),
            ("100-200", "", "100-200"),
            ("", "100 to 200", "100-200"),
            ("9" * 60, "", "999999-"),
        ):
            with self.subTest(low=low, high=high):
                self.assertEqual(read_typed(low=low, high=high), option)

    def test_prices_part_a_list_where_its_pieces_lie(self) -> None:
        for prices, steps in (
            ([40] * 2, []),
            ([40] * 6 + [150] * 9, [50, None]),
            (
                [20, 40, 80, 150, 400, 900, 1500, 3000] * 5,
                [50, 100, 200, 500, 1000, 2000, None],
            ),
            ([110] * 10 + [190] * 10 + [450] * 3, [150, 200, None]),
        ):
            with self.subTest(prices=len(prices)):
                spans = list_price_spans(prices=[Decimal(price) for price in prices])
                self.assertEqual([span.high for span in spans], steps)
                self.assertFalse(any(span.low for span in spans[:-1]))

    def test_sizes_follow_one_another_without_a_gap(self) -> None:
        for sizes, spans in (
            ([400] * 9, []),
            (
                [100] * 3 + [250] * 3 + [900] * 3,
                [(0, 20), (20, 30), (30, 50), (50, 80), (80, None)],
            ),
            ([310] * 5 + [450] * 5, [(0, 40), (40, None)]),
        ):
            with self.subTest(sizes=len(sizes)):
                found = list_size_spans(sizes=sizes)
                self.assertEqual(found, [Span(low=a, high=b) for a, b in spans])


class CategoryFilterTests(TestCase):
    """Two themes: Sculptures with animals and birds, Garden with fountains."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        kinds = make_filter("Kind", "Statue", "Fountain", "Bird bath")
        cls.subjects = make_filter("Subject", "Horses", "Owls")
        cls.sculptures = make_category("Sculptures", sortable_order=0)
        cls.garden = make_category("Garden", sortable_order=1)
        cls.animals = make_category("Animals", parent=cls.sculptures)
        cls.birds = make_category("Birds", parent=cls.sculptures)
        cls.fountains = make_category("Fountains", parent=cls.garden)
        statue, horses = kinds["statue"], cls.subjects["horses"]
        owls = cls.subjects["owls"]
        make_pieces(7, "Horse", statue, horses, category=cls.animals)
        make_pieces(5, "Owl", statue, owls, category=cls.birds)
        for n, kind in enumerate(("fountain", "bird-bath") * 4):
            make_piece(f"Jet {n}", kinds[kind], horses, category=cls.fountains)
        group = CollectionGroup.objects.create(
            name="By subject", slug="by-subject", attribute=horses.attribute
        )
        cls.horses = make_collection("Horses", [horses], group=group)
        cls.fountain = kinds["fountain"]

    def category_facet(self, **selected: list[str]) -> list[Any]:
        listing = get_page_list(page=None, selected=selected)
        facet = next(row for row in listing.facets if row.key == "category")
        return [
            (
                group.name,
                [(row.value, row.count, row.is_selected) for row in group.options],
            )
            for group in facet.groups
        ]

    def test_all_pieces_are_filtered_by_the_subcategories_under_their_themes(
        self,
    ) -> None:
        self.assertEqual(
            self.category_facet(),
            [
                ("Garden", [("fountains", 8, False)]),
                ("Sculptures", [("animals", 7, False), ("birds", 5, False)]),
            ],
        )

    def test_a_theme_in_an_address_stands_among_the_choices(self) -> None:
        listing = get_page_list(page=None, selected={"category": ["sculptures"]})
        self.assertEqual(listing.total, 12)
        self.assertEqual(listing.selected, {"category": ["sculptures"]})
        self.assertIn(
            ("", [("sculptures", 12, True)]),
            self.category_facet(category=["sculptures"]),
        )

    def test_the_filter_of_another_page_shows_only_while_it_is_set(self) -> None:
        for page, selected, key, total in (
            (self.garden, {"category": ["fountains"], "kind": ["fountain"]}, "kind", 4),
            (self.horses, {"category": ["animals"]}, "category", 7),
        ):
            with self.subTest(page=page.name):
                listing = get_page_list(page=page, selected=selected)
                self.assertEqual(listing.total, total)
                self.assertIn(key, [facet.key for facet in listing.facets])
                plain = get_page_list(page=page, selected={})
                self.assertNotIn(key, [facet.key for facet in plain.facets])

    def test_a_page_is_filtered_by_what_divides_it(self) -> None:
        make_pieces(3, "Pond", self.fountain, category=self.garden)
        for page, key in (
            (self.sculptures, None),
            (self.horses, "kind"),
            (None, "category"),
        ):
            with self.subTest(page=page):
                listing = get_page_list(page=page, selected={})
                keys = {facet.key for facet in listing.facets}
                self.assertEqual(keys & {"kind", "category"}, {key} - {None})

    def test_the_theme_and_the_subcategory_agree_with_the_quick_filter(self) -> None:
        for slug, count in (("sculptures", 12), ("animals", 7), ("garden", 8)):
            with self.subTest(category=slug):
                found = filter_products(
                    products=list_products(), selected={"category": [slug]}
                )
                self.assertEqual(found.count(), count)


class CollectionTests(TestCase):
    """A bronze and a marble fountain for outdoors, a bronze horse and a brass bell."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        cls.material = make_filter("Material", "Bronze", "Marble", "Brass")
        cls.outdoors = make_filter("Outdoors", "All year")["all-year"]
        cls.garden = make_category("Garden")
        fountains = make_category("Fountains", parent=cls.garden)
        cls.sculptures = make_category("Sculptures")
        bronze, marble, brass = cls.material.values()
        cls.frog = make_piece(
            "Frog", bronze, cls.outdoors, price=100, size_cm=30, category=fountains
        )
        cls.nymph = make_piece(
            "Nymph", marble, cls.outdoors, price=900, size_cm=150, category=fountains
        )
        cls.horse = make_piece(
            "Horse", bronze, price=50, size_cm=40, category=cls.sculptures
        )
        cls.bell = make_piece("Bell", brass, price=20, category=cls.sculptures)

    def held(self, collection: Collection) -> set[Product]:
        products = Product.objects.filter(
            pk__in=get_collection_product_ids(collection=collection)
        )
        return set(products)

    def test_a_piece_belongs_when_it_fits_one_line_whole(self) -> None:
        bronze, marble, brass = self.material.values()
        for name, lines, found in (
            ("two filters", [[bronze, self.outdoors]], {self.frog}),
            ("one filter", [[bronze, brass]], {self.frog, self.horse, self.bell}),
            ("two lines", [[marble], [brass]], {self.nymph, self.bell}),
            ("a theme", [[self.garden]], {self.frog, self.nymph}),
            ("a theme and a value", [[self.garden, bronze]], {self.frog}),
            ("nothing named", [[]], set()),
            ("no line", [], set()),
        ):
            with self.subTest(name):
                self.assertEqual(self.held(make_collection(name, *lines)), found)

    def test_a_line_takes_the_lower_end_of_a_range_and_not_the_upper(self) -> None:
        for name, limits, found in (
            ("from 50", {"price_from": 50}, {self.frog, self.nymph, self.horse}),
            ("below 50", {"price_below": 50}, {self.bell}),
            ("50 to 100", {"price_from": 50, "price_below": 100}, {self.horse}),
            ("from 40 cm", {"size_from_cm": 40}, {self.nymph, self.horse}),
            ("below 40 cm", {"size_below_cm": 40}, {self.frog}),
        ):
            with self.subTest(name):
                collection = make_collection(name)
                add_line(collection, **limits)
                self.assertEqual(self.held(collection), found)

    def test_a_line_can_ask_for_stock_and_for_a_parcel(self) -> None:
        sell_out(self.bell)
        stocked = make_collection("In stock")
        add_line(stocked, self.sculptures, is_in_stock=True)
        self.assertEqual(self.held(stocked), {self.horse})
        parcels = make_collection("By parcel")
        add_line(parcels, self.sculptures, is_parcel=True)
        self.assertEqual(self.held(parcels), set())
        allow_parcels()
        self.assertEqual(self.held(parcels), {self.horse, self.bell})

    def test_pinned_pieces_come_first_and_need_no_line(self) -> None:
        collection = make_collection("Bronze", [self.material["bronze"]])
        for product, order in ((self.bell, 1), (self.horse, 2)):
            CollectionProduct.objects.create(
                collection=collection, product=product, sortable_order=order
            )
        products = list_collection_products(collection=collection)
        self.assertEqual(
            list(products.order_by(F("position").asc(nulls_last=True))),
            [self.bell, self.horse, self.frog],
        )

    def test_a_piece_that_is_not_listed_or_is_left_out_belongs_to_none(self) -> None:
        collection = make_collection("Bronze", [self.material["bronze"]])
        for product, fields in (
            (self.frog, {"is_out_of_collections": True}),
            (self.horse, {"is_adult": True}),
        ):
            CollectionProduct.objects.create(collection=collection, product=product)
            Product.objects.filter(pk=product.pk).update(**fields)
        self.assertEqual(self.held(collection), set())


class CountPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        cls.values = make_filter("Subject", "Dogs", "Women")
        cls.garden = make_category("Garden", is_open=False)
        cls.fountains = make_category("Fountains", is_open=False, parent=cls.garden)
        cls.dogs = make_collection("Dogs", [cls.values["dogs"]], is_open=False)
        cls.pieces = make_pieces(10, "Dog", cls.values["dogs"], category=cls.fountains)

    def count(self) -> tuple[int, bool]:
        count_pages()
        self.dogs.refresh_from_db()
        return self.dogs.stock_count, self.dogs.is_open

    def test_a_page_opens_with_ten_pieces_in_stock_and_closes_below_six(self) -> None:
        sell_out(self.pieces[0])
        self.assertEqual(self.count(), (9, False))
        Product.objects.update(product_type=self.pieces[1].product_type)
        self.assertEqual(self.count(), (10, True))
        sell_out(*self.pieces[:4])
        self.assertEqual(self.count(), (6, True))
        sell_out(self.pieces[4])
        self.assertEqual(self.count(), (5, False))
        sell_out(self.pieces[5])
        self.assertEqual(self.count(), (4, False))

    def test_the_count_names_the_pages_that_turned(self) -> None:
        with self.assertLogs("discovery.services", "INFO") as logs:
            result = count_pages()
        self.assertEqual(result.opened, ["Fountains", "Garden", "Dogs"])
        self.assertEqual(result.closed, [])
        self.assertIn("3, opened 3, closed 0", logs.output[0])
        self.assertEqual(count_pages().opened, [])

    def test_a_theme_counts_the_pieces_of_its_active_subcategories(self) -> None:
        count_pages()
        self.garden.refresh_from_db()
        self.assertEqual((self.garden.stock_count, self.garden.is_open), (10, True))
        Category.objects.filter(pk=self.fountains.pk).update(is_active=False)
        count_pages()
        self.garden.refresh_from_db()
        self.assertEqual((self.garden.stock_count, self.garden.is_open), (0, False))

    def test_a_count_is_no_edit(self) -> None:
        edited = self.dogs.last_updated_at
        self.count()
        self.assertEqual(self.dogs.last_updated_at, edited)

    @page_settings
    def test_a_cover_shows_what_the_page_holds_most(self) -> None:
        chess = make_piece("Chess", self.values["dogs"], tier=Product.Tier.FIRST)
        lady, dog = self.pieces[:2]
        give(self.values["women"], lady)
        photos = {
            product: ProductImage.objects.create(
                product=product, image=ContentFile(png(), name="p.png")
            )
            for product in (chess, lady, dog)
        }
        self.count()
        self.assertEqual(self.dogs.cover, photos[dog])
        CollectionProduct.objects.create(collection=self.dogs, product=chess)
        self.count()
        self.assertEqual(self.dogs.cover, photos[chess])

    @page_settings
    def test_a_chosen_piece_covers_each_page_it_was_chosen_for(self) -> None:
        chosen, *others = self.pieces[:3]
        photos = {
            product: ProductImage.objects.create(
                product=product, image=ContentFile(png(), name="p.png")
            )
            for product in (chosen, *others)
        }
        gifts = make_collection("Gifts", [self.values["dogs"]])
        for collection in (gifts, self.dogs):
            CollectionProduct.objects.create(collection=collection, product=chosen)
        Category.objects.filter(pk=self.garden.pk).update(lead_product=chosen)
        self.count()
        for page in (gifts, self.garden, self.fountains):
            page.refresh_from_db()
        self.assertEqual(
            {page.cover for page in (gifts, self.dogs, self.garden)}, {photos[chosen]}
        )
        left = [photos[product] for product in others]
        self.assertIn(self.fountains.cover, left)
        sell_out(chosen)
        self.count()
        self.assertIn(self.dogs.cover, left)

    @page_settings
    def test_a_piece_that_is_left_out_of_collections_covers_no_page(self) -> None:
        figure, dog = self.pieces[:2]
        photos = [
            ProductImage.objects.create(
                product=product, image=ContentFile(png(), name="p.png")
            )
            for product in (figure, dog)
        ]
        Product.objects.filter(pk=figure.pk).update(is_out_of_collections=True)
        count_pages()
        self.fountains.refresh_from_db()
        self.assertEqual(self.fountains.stock_count, 10)
        self.assertEqual(self.fountains.cover, photos[1])


class SeasonTests(SimpleTestCase):
    def test_each_part_of_the_year_leads_with_its_pages(self) -> None:
        for day, entry, page in (
            (date(2027, 1, 1), "lighting", "lamps"),
            (date(2027, 2, 1), "gifts", "gifts-for-a-couple"),
            (date(2027, 2, 14), "gifts", "gifts-for-a-couple"),
            (date(2027, 2, 15), "lighting", "lamps"),
            (date(2028, 2, 29), "lighting", "lamps"),
            (date(2027, 3, 1), "garden", "fountains"),
            (date(2027, 6, 30), "garden", "fountains"),
            (date(2027, 7, 1), "garden", "garden-terrace"),
            (date(2027, 10, 1), "lighting", "lanterns"),
            (date(2027, 11, 1), "gifts", "gifts-under-50"),
            (date(2027, 12, 31), "gifts", "gifts-under-50"),
        ):
            with self.subTest(day=day):
                season = get_season(today=day)
                self.assertEqual((season.entries[0], season.pages[0]), (entry, page))

    def test_every_page_of_the_year_is_one_that_the_shop_seeds(self) -> None:
        structure = json.loads(STRUCTURE.read_text("utf-8"))
        listed = json.loads(COLLECTIONS.read_text("utf-8"))
        themes = {row["slug"] for row in structure["categories"]}
        below = {
            row["slug"]
            for theme in structure["categories"]
            for row in theme["subcategories"]
        }
        collections = {row["slug"]: row for row in listed["collections"]}
        entries = themes | {row["slug"] for row in listed["groups"] if "lists" in row}
        entries |= {slug for slug, row in collections.items() if row.get("in_menu")}
        gifts = {
            slug for slug, row in collections.items() if row.get("group") == "gifts"
        }
        for start, season in SEASONS:
            with self.subTest(start=start):
                self.assertLessEqual(set(season.entries), entries)
                self.assertLessEqual(set(season.pages), below | set(collections))
                self.assertLessEqual(set(season.gifts), gifts)


class PagesTestCase(TestCase):
    """A small shop: two themes, a subject, a material, two gifts and a room."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        cls.kinds = make_filter("Kind", "Statue", "Bookend", "Fountain", "Bird bath")
        cls.subjects = make_filter("Subject", "Horses", "Owls", "Dogs")
        cls.materials = make_filter("Material", "Bronze", "Brass")
        cls.sculptures = make_category("Sculptures", sortable_order=0)
        cls.garden = make_category(
            "Garden", sortable_order=1, all_label="Everything for the garden"
        )
        cls.animals = make_category("Animals", parent=cls.sculptures)
        cls.birds = make_category("Birds", parent=cls.sculptures, sortable_order=1)
        cls.fountains = make_category("Fountains", parent=cls.garden)
        horses, owls, dogs = cls.subjects.values()
        cls.by_subject = CollectionGroup.objects.create(
            name="By subject",
            slug="by-subject",
            all_label="All subjects",
            attribute=horses.attribute,
        )
        cls.horses, cls.owls, cls.dogs = (
            make_collection(
                name, [value], group=cls.by_subject, section=section, home_order=order
            )
            for name, value, section, order in (
                ("Horses", horses, "Animals", 2),
                ("Owls", owls, "Birds", 1),
                ("Dogs", dogs, "Animals", None),
            )
        )
        cls.gifts = CollectionGroup.objects.create(
            name="Gifts", slug="gifts", all_label="All gifts", sortable_order=1
        )
        cls.cheap = make_collection(
            "Gifts under €50",
            slug="gifts-under-50",
            short_name="Under €50",
            group=cls.gifts,
        )
        add_line(cls.cheap, price_below=50)
        cls.couple = make_collection(
            "Gifts for a couple",
            slug="gifts-for-a-couple",
            group=cls.gifts,
            sortable_order=1,
        )
        cls.with_horses = make_collection(
            "Gifts with horses",
            short_name="Horses",
            group=cls.gifts,
            section="By interest",
            opens_collection=cls.horses,
            sortable_order=2,
        )
        add_line(cls.with_horses, horses, price_below=200, is_in_stock=True)
        cls.rooms = CollectionGroup.objects.create(
            name="By room", slug="by-room", all_label="All rooms", sortable_order=2
        )
        cls.terrace = make_collection("Garden & terrace", [cls.garden], group=cls.rooms)
        cls.bronze = make_collection(
            "Bronze",
            [cls.materials["bronze"]],
            is_in_menu=True,
            all_label="Everything in bronze",
        )
        cls.statues = make_collection(
            "Garden statues", [cls.sculptures], theme=cls.garden
        )


@page_settings
class MenuTests(PagesTestCase):
    def test_a_theme_lists_what_stands_under_it(self) -> None:
        self.horses.listed_in.add(self.sculptures)
        sculptures, garden = get_menu().themes
        self.assertEqual(
            [link.name for link in sculptures.subcategories],
            ["Animals", "Birds", "Garden statues"],
        )
        self.assertEqual([link.name for link in sculptures.collections], ["Horses"])
        self.assertEqual(
            [link.name for link in garden.subcategories],
            ["Garden statues", "Fountains"],
        )
        self.assertEqual(garden.all_label, "Everything for the garden")
        self.assertEqual(sculptures.all_label, "All sculptures")
        self.assertEqual(garden.more_label, "More in Garden")
        self.assertEqual(sculptures.more_label, "More sculptures")

    def test_an_index_page_lists_its_collections_under_their_headings(self) -> None:
        groups = {group.slug: group for group in get_menu().groups}
        self.assertEqual(
            [
                (section.name, [link.name for link in section.links])
                for section in groups["gifts"].sections
            ],
            [("", ["Under €50", "Gifts for a couple"]), ("By interest", ["Horses"])],
        )
        self.assertEqual(
            groups["gifts"].sections[1].links[0].url,
            f"{get_page_url(page=self.horses)}?price=0-200",
        )

    def test_a_page_with_too_few_pieces_is_left_out(self) -> None:
        for page in (self.birds, self.horses, self.bronze, self.terrace, self.garden):
            type(page).objects.filter(pk=page.pk).update(is_open=False)
        menu = get_menu()
        self.assertEqual([theme.slug for theme in menu.themes], ["sculptures"])
        self.assertEqual(menu.collections, [])
        self.assertEqual([group.slug for group in menu.groups], ["by-subject", "gifts"])
        names = [
            link.name for section in menu.groups[0].sections for link in section.links
        ]
        self.assertEqual(names, ["Dogs", "Owls"])

    def test_the_collection_of_an_index_page_has_no_link_of_its_own(self) -> None:
        self.gifts.listed_collection = self.cheap
        self.gifts.save()
        groups = {group.slug: group for group in get_menu().groups}
        names = [link.name for link in groups["gifts"].sections[0].links]
        self.assertEqual(names, ["Gifts for a couple"])

    def test_a_link_opens_its_own_page_while_the_other_one_is_offline(self) -> None:
        couples = make_category("Couples", is_active=False)
        self.couple.opens_category = couples
        self.couple.save()
        Collection.objects.filter(pk=self.horses.pk).update(is_published=False)
        groups = {group.slug: group for group in get_menu().groups}
        for sections in (
            groups["gifts"].sections,
            list_group_sections(group=self.gifts),
        ):
            urls = {link.name: link.url for part in sections for link in part.links}
            self.assertEqual(urls["Horses"], "/collection/gifts-with-horses/")
            self.assertEqual(
                urls["Gifts for a couple"], "/collection/gifts-for-a-couple/"
            )

    def test_the_menu_takes_as_many_queries_with_more_pages(self) -> None:
        for name in ("Cats", "Frogs", "Bears"):
            make_category(name, parent=self.sculptures)
            make_collection(f"{name} & co", group=self.by_subject)
        with self.assertNumQueries(8):
            get_menu()

    def test_the_first_index_pages_have_panels_with_photos(self) -> None:
        material = CollectionGroup.objects.create(
            name="By material", slug="by-material", sortable_order=9
        )
        glass = make_collection("Glass", [self.materials["bronze"]], group=material)
        cover = make_cover(product=make_piece("Urn", category=self.garden))
        Collection.objects.filter(pk__in=[glass.pk, self.terrace.pk]).update(
            cover=cover
        )
        groups = {group.slug: group for group in get_menu().groups}
        self.assertEqual(
            {slug: group.has_panel for slug, group in groups.items()},
            {"by-subject": True, "gifts": True, "by-room": True, "by-material": False},
        )
        for slug, has_photos in (("by-room", True), ("by-material", False)):
            with self.subTest(slug=slug):
                (link,) = groups[slug].sections[0].links
                self.assertEqual(link.photo is not None, has_photos)


@page_settings
class HomeLinksTests(PagesTestCase):
    def links(self, day: date) -> Any:
        with mock.patch("django.utils.timezone.localdate", return_value=day):
            return get_home_links(menu=get_menu())

    def test_the_season_leads_the_entries_and_brings_its_pages(self) -> None:
        self.gifts.listed_collection = self.cheap
        self.gifts.save()
        for day, entries, pages in (
            (
                date(2027, 5, 1),
                ["Garden", "Sculptures", "Bronze", "Gifts"],
                ["Fountains"],
            ),
            (
                date(2027, 7, 1),
                ["Garden", "Bronze", "Gifts", "Sculptures"],
                ["Garden & terrace", "Garden statues", "Gifts for a couple"],
            ),
            (
                date(2027, 12, 1),
                ["Gifts", "Sculptures", "Garden", "Bronze"],
                ["Under €50"],
            ),
        ):
            with self.subTest(day=day):
                links = self.links(day)
                self.assertEqual([link.name for link in links.entries], entries)
                self.assertEqual([link.name for link in links.season], pages)
                self.assertEqual(
                    [theme.link.name for theme in links.themes],
                    [name for name in entries if name in ("Sculptures", "Garden")],
                )
                self.assertEqual(
                    [link.name for link in links.others],
                    ["All gifts", "Everything in bronze"],
                )

    def test_a_theme_with_a_cut_out_brings_the_trimmed_photo(self) -> None:
        cover = make_cover(product=make_piece("Urn", category=self.garden))
        Category.objects.filter(pk=self.garden.pk).update(cover=cover)
        plain = {
            theme.link.name: theme for theme in self.links(date(2027, 5, 1)).themes
        }
        self.assertIn(".webp", plain["Garden"].cutout)
        self.assertEqual(plain["Sculptures"].cutout, "")
        self.assertFalse(plain["Garden"].hangs)


@page_settings
class PickerTests(PagesTestCase):
    """The terrace has three jets, three basins and five giants, dearer each time."""

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        cls.jets, cls.basins, cls.giants = (
            make_pieces(
                count, name, cls.kinds[kind], category=cls.fountains, price=price
            )
            for count, name, kind, price in (
                (3, "Jet", "fountain", 30),
                (3, "Basin", "bird-bath", 90),
                (5, "Giant", "statue", 400),
            )
        )

    def picker(self, **asked: str) -> Any:
        return get_picker(**asked)

    def pick(self, **asked: str) -> Any:
        return self.picker(**asked).pick

    def photo(self, page: Collection, product: Product) -> None:
        Room.objects.bulk_create(
            [
                Room(
                    title=page.name,
                    product=product,
                    collection=page,
                    image="content/room/a.webp",
                    pin_left=50,
                    pin_top=50,
                )
            ]
        )

    def test_it_offers_the_open_rooms_and_the_subjects_with_a_place(self) -> None:
        make_collection("Pond", group=self.rooms, is_open=False)
        picker = self.picker()
        self.assertEqual([one.link.name for one in picker.rooms], ["Garden & terrace"])
        self.assertEqual([one.link.name for one in picker.subjects], ["Owls", "Horses"])
        self.assertEqual(picker.all_subjects.name, "All subjects")
        self.assertEqual(picker.subjects[0].link.url, "/collection/owls/")
        self.assertEqual(picker.subjects[0].url, "/?subject=owls")
        with mock.patch("discovery.selectors.picker.HOME_SUBJECTS", 1):
            picker = self.picker()
        self.assertEqual([one.link.name for one in picker.subjects], ["Owls"])
        Collection.objects.update(is_open=False)
        self.assertIsNone(get_picker())

    def test_the_first_room_with_its_pictured_piece_in_stock_is_open(self) -> None:
        study, hall = (
            make_collection(name, [self.garden], group=self.rooms, sortable_order=order)
            for order, name in enumerate(("Study", "Hall"), start=1)
        )
        for asked in ({}, {"room": "no-such-room"}, {"room": "owls"}):
            with self.subTest(asked=asked):
                picker = self.picker(**asked)
                self.assertEqual(picker.pick.link.name, "Garden & terrace")
                self.assertFalse(picker.is_asked)
        self.photo(study, self.jets[0])
        self.photo(hall, self.jets[1])
        self.assertEqual(self.pick().link.name, "Study")
        sell_out(self.jets[0])
        self.assertEqual(self.pick().link.name, "Hall")
        picker = self.picker(room="study")
        self.assertEqual((picker.key, picker.is_asked), ("room", True))
        self.assertEqual([one.is_picked for one in picker.rooms], [False, True, False])

    def test_each_limit_counts_the_pieces_in_stock_and_leads_to_them(self) -> None:
        sell_out(self.jets[0])
        pick = self.pick(room="garden-terrace", price="0-100")
        self.assertEqual(
            [(limit.label, limit.total) for limit in pick.limits],
            [("€50", 2), ("€100", 5), ("€200", 5), ("€500", 10), ("Any", 10)],
        )
        self.assertEqual(
            (pick.limit.name, pick.limit.url, pick.limit.page_url),
            (
                "Up to €100",
                "/?room=garden-terrace&price=0-100",
                "/collection/garden-terrace/?price=0-100",
            ),
        )
        self.assertEqual({piece.name[:3] for piece in pick.pieces}, {"Jet", "Bas"})
        listing = self.client.get(pick.limit.page_url)
        self.assertEqual(listing.context["total"], 5)

    def test_few_pieces_point_to_the_next_limit_that_has_enough(self) -> None:
        few = self.pick(room="garden-terrace", price="0-50")
        self.assertEqual((few.limit.total, few.wider.name), (3, "Up to €100"))
        self.assertIsNone(self.pick(room="garden-terrace", price="0-100").wider)
        Product.objects.filter(name__startswith="Jet").update(is_published=False)
        raised = self.pick(room="garden-terrace", price="0-50")
        self.assertEqual((raised.limit.name, raised.limit.total), ("Up to €100", 3))
        self.assertEqual(raised.wider.name, "Up to €500")
        sell_out(*self.basins, *self.giants)
        empty = self.pick(room="garden-terrace", price="0-50")
        self.assertEqual((empty.limit.name, empty.pieces), ("Any price", []))
        self.assertIsNone(empty.wider)

    def test_one_of_each_kind_comes_before_a_second_of_any(self) -> None:
        pieces = self.pick(room="garden-terrace").pieces
        self.assertEqual(len(pieces), 10)
        self.assertEqual(
            {piece.name[:3] for piece in pieces[:3]}, {"Jet", "Bas", "Gia"}
        )

    def test_the_pictured_piece_leads_while_it_fits(self) -> None:
        giant = self.giants[-1]
        self.photo(self.terrace, giant)
        pick = self.pick(room="garden-terrace")
        self.assertEqual((pick.pieces[0], len(pick.pieces)), (giant, 7))
        self.assertTrue(pick.link.photo.is_styled)
        cheap = self.pick(room="garden-terrace", price="0-100")
        self.assertNotIn(giant, cheap.pieces)
        self.assertEqual(cheap.photo.product, giant)
        sell_out(giant)
        sold_out = self.pick(room="garden-terrace")
        self.assertNotIn(giant, sold_out.pieces)
        self.assertTrue(sold_out.photo.product.is_sold_out)

    def test_a_subject_that_opens_a_category_leads_there(self) -> None:
        make_pieces(5, "Owl", self.kinds["statue"], category=self.birds, price=80)
        Collection.objects.filter(pk=self.owls.pk).update(opens_category=self.birds)
        picker = self.picker(subject="owls", price="0-100")
        self.assertEqual((picker.key, picker.pick.limit.total), ("subject", 5))
        self.assertEqual(picker.pick.limit.page_url, "/category/birds/?price=0-100")
        self.assertIsNone(picker.pick.photo)

    def test_it_takes_as_many_queries_with_more_rooms(self) -> None:
        with CaptureQueriesContext(connection) as before:
            get_picker(room="garden-terrace")
        for name in ("Pond", "Hall", "Study"):
            make_collection(name, [self.garden], group=self.rooms)
        with self.assertNumQueries(len(before)):
            get_picker(room="garden-terrace")


@page_settings
class PageLinksTests(PagesTestCase):
    def quick(self, page: Any, **selected: list[str]) -> Any:
        listing = get_page_list(page=page, selected=selected)
        return get_quick_links(page=page, listing=listing)

    def pictures(self, page: Any, **selected: list[str]) -> list[Any]:
        row = self.quick(page, **selected)
        return [(link.name, link.total, link.is_current) for link in row.links]

    def names(self, links: list[Any]) -> list[str]:
        return [link.name for link in links]

    def addresses(self, section: Any) -> list[str]:
        return [link.url for link in (*section.links, section.whole)]

    def fill(self, *, foxes: int = 1) -> None:
        horses, owls, _ = self.subjects.values()
        statue, bookend = self.kinds["statue"], self.kinds["bookend"]
        make_pieces(6, "Horse", statue, horses, category=self.animals)
        make_pieces(5, "End", bookend, horses, category=self.animals)
        make_pieces(foxes, "Fox", statue, category=self.animals, price=500)
        make_pieces(5, "Owl", statue, owls, category=self.birds)
        make_pieces(6, "Eagle", statue, category=self.birds, price=300)
        make_pieces(5, "Jet", self.kinds["fountain"], horses, category=self.fountains)

    def test_a_theme_has_a_picture_of_each_of_its_pages(self) -> None:
        self.fill()
        self.assertEqual(
            self.pictures(self.garden),
            [
                ("All except garden statues", 5, True),
                ("Garden statues", 23, False),
                ("Fountains", 5, False),
            ],
        )

    def test_the_filters_go_along_and_an_empty_page_leaves(self) -> None:
        self.fill()
        self.assertEqual(
            self.pictures(self.sculptures, subject=["owls"]),
            [("All", 5, True), ("Birds", 5, False), ("Garden statues", 5, False)],
        )
        _, birds, _ = self.quick(self.sculptures, subject=["owls"]).links
        self.assertEqual(birds.url, f"{get_page_url(page=self.birds)}?subject=owls")

    def test_a_subcategory_sets_its_kinds_or_else_its_subjects(self) -> None:
        self.fill(foxes=5)
        row = self.quick(self.animals)
        self.assertEqual((row.key, row.label, row.more), ("kind", "Animals: types", 0))
        self.assertEqual(
            [(link.slug, link.selected) for link in row.links],
            [
                ("all", {}),
                ("kind-statue", {"kind": ["statue"]}),
                ("kind-bookend", {"kind": ["bookend"]}),
            ],
        )
        give(self.subjects["dogs"], *Product.objects.filter(name__startswith="Eagle"))
        make_pieces(4, "Wren", self.kinds["statue"], category=self.birds)
        self.assertEqual(
            self.pictures(self.birds),
            [("All", 15, True), ("Dogs", 6, False), ("Owls", 5, False)],
        )

    def test_a_list_too_short_for_filters_has_no_picture_that_sets_one(self) -> None:
        self.fill()
        row = self.quick(self.animals)
        self.assertEqual((row.key, row.label), ("", "More sculptures"))
        found = get_product_list(
            products=list_products().filter(name__regex="^(Owl|Jet)"),
            selected={},
            categories=get_first_categories(),
        )
        self.assertEqual(found.total, 10)
        self.assertIsNone(get_quick_links(page=None, listing=found, is_search=True))

    def test_a_page_that_nothing_divides_shows_the_pages_beside_it(self) -> None:
        self.fill()
        row = self.quick(self.birds, price=["0-200"])
        self.assertEqual((row.key, row.label), ("", "More sculptures"))
        self.assertEqual(
            self.pictures(self.birds, price=["0-200"]),
            [
                ("All sculptures", 16, False),
                ("Birds", 5, True),
                ("Animals", 11, False),
                ("Garden statues", 16, False),
            ],
        )
        for tile in row.links:
            with self.subTest(link=tile.name):
                self.assertTrue(tile.url.endswith("?price=0-200"))

    def test_a_page_that_mixes_themes_leads_with_one_of_each(self) -> None:
        self.fill()
        give(self.materials["bronze"], *Product.objects.all())
        links = self.quick(self.bronze).links
        self.assertEqual(self.names(links), ["All", "Animals", "Fountains", "Birds"])
        self.assertEqual(links[1].selected, {"category": ["animals"]})

    def test_a_picture_changes_its_own_filter_and_keeps_the_others(self) -> None:
        self.fill(foxes=5)
        chosen = {"kind": ["statue"], "price": ["0-200"]}
        self.assertEqual(
            self.pictures(self.animals, **chosen),
            [("All", 11, False), ("Statue", 6, True), ("Bookend", 5, False)],
        )
        kept = {"price": ["0-200"]}
        self.assertEqual(
            [link.selected for link in self.quick(self.animals, **chosen).links],
            [kept, kept, {"kind": ["bookend"], **kept}],
        )

    def test_an_index_page_has_a_picture_of_each_collection(self) -> None:
        self.fill()
        for name, price in (("Pin", 20), ("Tie Pin", 20), ("Brooch", 40)):
            make_piece(name, self.subjects["horses"], category=self.birds, price=price)
        add_line(self.couple, self.birds)
        self.gifts.listed_collection = self.cheap
        self.gifts.save()
        self.assertEqual(
            self.pictures(self.gifts),
            [
                ("Gifts under €50", 3, True),
                ("Gifts for a couple", 14, False),
                ("Horses", 19, False),
            ],
        )
        horses = self.quick(self.gifts, price=["0-30"]).links[-1]
        self.assertEqual(horses.url, f"{get_page_url(page=self.horses)}?price=0-30")

    def test_the_pictures_take_as_many_queries_with_more_collections(self) -> None:
        self.fill()
        self.gifts.listed_collection = self.cheap
        self.gifts.save()
        listing = get_page_list(page=self.gifts, selected={})
        with CaptureQueriesContext(connection) as before:
            get_quick_links(page=self.gifts, listing=listing)
        for name, value in self.subjects.items():
            make_collection(f"Gifts of {name}", [value], group=self.gifts)
        with self.assertNumQueries(len(before)):
            get_quick_links(page=self.gifts, listing=listing)

    def test_a_piece_left_out_of_collections_is_on_no_picture(self) -> None:
        self.fill(foxes=5)
        ends = Product.objects.filter(name__startswith="End")
        for end in ends:
            make_cover(product=end)
        self.assertIsNotNone(self.quick(self.animals).links[-1].photo)
        ends.update(is_out_of_collections=True)
        self.assertIsNone(self.quick(self.animals).links[-1].photo)

    def test_a_row_holds_eleven_pictures_and_the_chosen_one_among_them(self) -> None:
        values = make_filter("Style", *(f"Style {n}" for n in range(11)))
        self.birds.link_attribute = values["style-0"].attribute
        self.birds.save()
        for n, value in enumerate(values.values()):
            make_pieces(5, f"Bird {n}", value, category=self.birds)
            if n == 9:
                full = self.quick(self.birds)
        self.assertEqual((len(full.links), full.more), (11, 0))
        for selected, last in (({}, "Style 8"), ({"style": ["style-10"]}, "Style 10")):
            with self.subTest(selected=selected):
                row = self.quick(self.birds, **selected)
                self.assertEqual((len(row.links), row.more), (10, 2))
                self.assertEqual(row.links[-1].name, last)

    def test_a_subject_chosen_on_a_category_leads_to_all_of_it(self) -> None:
        self.fill()
        for page, selected, name, query in (
            (self.animals, {"subject": ["horses"]}, "All 16 horses in the shop", ""),
            (
                self.animals,
                {"subject": ["horses"], "price": ["0-200"]},
                "16 horses in the shop",
                "?price=0-200",
            ),
            (self.animals, {"subject": ["horses"], "kind": ["bookend"]}, None, ""),
            (self.birds, {"subject": ["owls"]}, None, ""),
            (self.animals, {}, None, ""),
            (self.horses, {}, None, ""),
        ):
            with self.subTest(page=page.name, selected=selected):
                listing = get_page_list(page=page, selected=selected)
                link: Any = get_whole_subject(page=page, listing=listing)
                if name is None:
                    self.assertIsNone(link)
                else:
                    self.assertEqual(link.name, name)
                    self.assertEqual(
                        link.url, f"{get_page_url(page=self.horses)}{query}"
                    )

    def test_a_single_piece_elsewhere_gets_no_link(self) -> None:
        horses = self.subjects["horses"]
        make_pieces(2, "Horse", horses, category=self.animals)
        make_piece("Fox", category=self.animals, price=2000)
        make_piece("Steed", horses, category=self.fountains, price=900)
        for price, totals in (("0-1000", (2, 3)), ("800-1000", (0, None))):
            with self.subTest(price=price):
                selected = {"subject": ["horses"], "price": [price]}
                listing = get_page_list(page=self.animals, selected=selected)
                self.assertEqual(listing.selected, selected)
                link = get_whole_subject(page=self.animals, listing=listing)
                here, everywhere = totals
                self.assertEqual(listing.total, here)
                self.assertEqual(
                    link and link.name,
                    everywhere and f"{everywhere} horses in the shop",
                )

    def test_a_category_that_shows_a_part_of_its_subject_says_so(self) -> None:
        value = AttributeValue.objects.create(
            attribute=self.by_subject.attribute, name="Women", slug="women"
        )
        make_collection("Women", [value], group=self.by_subject)
        women = make_category("Women", parent=self.sculptures)
        make_pieces(3, "Nymph", value, category=women)
        listing = get_page_list(page=women, selected={})
        self.assertIsNone(get_whole_subject(page=women, listing=listing))
        make_pieces(4, "Bather", value, category=self.fountains)
        link: Any = get_whole_subject(page=women, listing=listing)
        self.assertEqual(link.name, "All 7 women in the shop")

    def test_a_category_ends_with_other_forms_and_its_neighbours(self) -> None:
        self.fill()
        listing = get_page_list(page=self.animals, selected={})
        forms, beside = get_next_pages(page=self.animals, listing=listing)
        self.assertEqual(forms.name, "Horses in other forms")
        self.assertEqual(
            [(link.name, link.url) for link in forms.links],
            [
                (
                    "Fountain",
                    f"{get_page_url(page=self.fountains)}?kind=fountain&subject=horses",
                )
            ],
        )
        self.assertEqual(beside.name, "More sculptures")
        self.assertEqual(self.names(beside.links), ["Birds", "Garden statues"])
        self.assertEqual(self.names([beside.whole]), ["All sculptures"])
        listing = get_page_list(page=self.animals, selected={"kind": ["statue"]})
        filtered = get_next_pages(page=self.animals, listing=listing)
        self.assertEqual(self.names(filtered), ["More sculptures"])
        self.assertEqual(filtered[0].links, beside.links)

    def test_a_neighbour_in_the_theme_keeps_the_filters_that_are_set(self) -> None:
        self.fill()
        chosen = {
            "subject": ["horses"],
            "kind": ["statue"],
            "material": ["bronze"],
            "price": ["0-200"],
        }
        for page in (self.animals, self.statues, self.horses):
            with self.subTest(page=page.name):
                everything = get_page_list(page=page, selected={})
                plain = get_next_pages(page=page, listing=everything)[-1]
                listing = replace(everything, selected=chosen)
                (kept,) = get_next_pages(page=page, listing=listing)
                query = "" if page is self.horses else "?material=bronze&price=0-200"
                self.assertEqual(
                    self.addresses(kept),
                    [f"{url}{query}" for url in self.addresses(plain)],
                )

    def test_a_collection_ends_with_the_ones_beside_it(self) -> None:
        Collection.objects.filter(pk=self.dogs.pk).update(stock_count=40)
        cats = make_collection("Cats", group=self.by_subject, section="Animals")
        under = make_collection("Bronze under €200", parent=self.bronze)
        for page, name, links, whole in (
            (self.horses, "More animals", ["Dogs", "Cats"], "All subjects"),
            (cats, "More animals", ["Dogs", "Horses"], "All subjects"),
            (
                self.statues,
                "More in Garden",
                ["Fountains"],
                "Everything for the garden",
            ),
            (self.bronze, "More in Bronze", ["Bronze under €200"], ""),
            (under, "More in Bronze", ["Bronze"], ""),
        ):
            with self.subTest(page=page.name):
                listing = get_page_list(page=page, selected={})
                (section,) = get_next_pages(page=page, listing=listing)
                self.assertEqual(self.names(section.links), links)
                opened = section.whole.name if section.whole else ""
                self.assertEqual((section.name, opened), (name, whole))

    def test_the_pages_over_a_page_follow_its_place(self) -> None:
        under = make_collection("Bronze under €200", parent=self.bronze)
        for page, parents in (
            (self.sculptures, []),
            (self.animals, [self.sculptures]),
            (self.statues, [self.garden]),
            (self.horses, [self.by_subject]),
            (self.bronze, []),
            (under, [self.bronze]),
            (self.by_subject, []),
        ):
            with self.subTest(page=page.name):
                self.assertEqual(list_parent_pages(page=page), parents)

    def test_a_page_that_is_offline_is_neither_over_nor_beside_another(self) -> None:
        under = make_collection("Bronze under €200", parent=self.bronze)
        type(self.garden).objects.filter(pk=self.garden.pk).update(is_active=False)
        type(self.bronze).objects.filter(pk=self.bronze.pk).update(is_published=False)
        for pk in (self.statues.pk, under.pk):
            page = Collection.objects.get(pk=pk)
            with self.subTest(page=page.name):
                self.assertEqual(list_parent_pages(page=page), [])
                listing = get_page_list(page=page, selected={})
                self.assertEqual(get_next_pages(page=page, listing=listing), [])

    def test_an_index_page_puts_the_gifts_of_the_season_first(self) -> None:
        for day, names in (
            (date(2027, 2, 1), ["Gifts for a couple", "Under €50"]),
            (date(2027, 12, 1), ["Under €50", "Gifts for a couple"]),
        ):
            with (
                self.subTest(day=day),
                mock.patch("django.utils.timezone.localdate", return_value=day),
            ):
                first, by_interest = list_group_sections(group=self.gifts)
                self.assertEqual(self.names(first.links), names)
                self.assertIsNone(first.whole)
                self.assertEqual(by_interest.name, "By interest")
                self.assertEqual(self.names([by_interest.whole]), ["All subjects"])


class PieceLinksTests(PagesTestCase):
    def links(self, product: Any, *, is_available: bool = True) -> Any:
        return get_piece_links(
            detail=get_product_detail(product=product),
            path=get_active_category_path(category=product.category),
            is_available=is_available,
        )

    def test_a_fact_links_to_the_page_of_its_value(self) -> None:
        statue, horses = self.kinds["statue"], self.subjects["horses"]
        bronze, brass = self.materials.values()
        colour = make_filter("Colour", "Brown")["brown"]
        horse = make_piece(
            "Horse", statue, horses, bronze, brass, colour, category=self.fountains
        )
        group = CollectionGroup.objects.create(
            name="By material", slug="by-material", attribute=bronze.attribute
        )
        make_collection("Brass", [brass], group=group, stock_count=1)
        Collection.objects.filter(pk=self.bronze.pk).update(group=group)
        Collection.objects.filter(slug__in=["horses", "bronze"]).update(stock_count=2)
        facts = {
            fact.name: [(value.name, value.url) for value in fact.values]
            for fact in self.links(horse).facts
        }
        self.assertEqual(
            facts,
            {
                "Subject": [("Horses", get_page_url(page=self.horses))],
                "Material": [("Bronze", get_page_url(page=self.bronze)), ("Brass", "")],
                "Colour": [("Brown", "")],
                "Room": [("Garden & terrace", get_page_url(page=self.terrace))],
            },
        )

    def test_a_piece_names_two_rooms_at_most_and_only_open_ones(self) -> None:
        for n in range(3):
            make_collection(f"Room {n}", [self.garden], group=self.rooms)
        Collection.objects.filter(slug="room-0").update(is_open=False)
        jet = make_piece("Jet", category=self.fountains)
        horse = make_piece("Horse", category=self.animals)
        rooms = {fact.name: fact.values for fact in self.links(jet).facts}["Room"]
        self.assertEqual([room.name for room in rooms], ["Garden & terrace", "Room 1"])
        self.assertEqual(self.links(horse).facts, [])

    def test_pieces_of_the_same_subject_follow_by_material_and_price(self) -> None:
        horses, bronze = self.subjects["horses"], self.materials["bronze"]
        shown, plain, near, far, _, sold = (
            make_piece(name, horses, *values, price=price, category=self.animals)
            for name, values, price in (
                ("Shown", [bronze], 100),
                ("Plain", [], 100),
                ("Near", [bronze], 120),
                ("Far", [bronze], 900),
                ("Farthest", [], 5000),
                ("Sold", [bronze], 100),
            )
        )
        sell_out(sold)
        other = make_piece("Fountain", horses, price=150, category=self.fountains)
        similar = self.links(shown).similar
        self.assertEqual(similar.name, "More horses")
        self.assertEqual(similar.whole.name, "All horses")
        self.assertEqual(similar.products, [near, far, plain, other])

    def test_a_piece_without_enough_of_its_subject_shows_its_category(self) -> None:
        owl = make_piece("Owl", self.subjects["owls"], category=self.birds)
        self.assertIsNone(self.links(owl).similar)
        make_piece("Owl Two", self.subjects["owls"], category=self.birds)
        self.assertEqual(self.links(owl).similar.name, "More owls")
        make_pieces(4, "Eagle", category=self.birds)
        similar = self.links(owl).similar
        self.assertEqual((similar.name, len(similar.products)), ("More birds", 4))

    def test_a_sold_out_piece_leads_to_the_closest_ones_in_stock(self) -> None:
        horses, dogs = self.subjects["horses"], self.subjects["dogs"]
        bronze, brass = self.materials.values()
        make = [
            ("Rearing Horse", [horses, bronze], 100, self.animals),
            ("Rearing Horse ", [horses, brass], 300, self.fountains),
            ("Pony", [horses, bronze], 300, self.animals),
            ("Brass Pony", [horses, brass], 110, self.animals),
            ("Rearing Horse  ", [horses, brass], 900, self.fountains),
            ("Bulldog", [dogs, bronze], 100, self.animals),
            ("Lamp", [bronze], 100, self.birds),
        ]
        sold, *others = (
            make_piece(name.strip(), *values, price=price, category=home, slug=f"p-{n}")
            for n, (name, values, price, home) in enumerate(make)
        )
        sell_out(sold)
        sold.refresh_from_db()
        self.assertEqual(self.links(sold).close, [])
        links = self.links(sold, is_available=False)
        self.assertEqual(links.close, others[:4])
        self.assertEqual(links.similar.products, others[4:])


class SearchTests(TestCase):
    """The tree, the collections and the search words of the shop with 50 pieces."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        allow_parcels()
        with mock.patch(
            "catalog.management.commands.seed_catalog.SEED_DIR", Path("no-photos")
        ):
            for command in ("seed_catalog", "seed_collections", "seed_search_words"):
                call_command(command, stdout=StringIO())
        for count, name, category, price, size_cm, values in (
            (12, "Galloping Horse", "animals", 100, 40, "sculptures horses bronze"),
            (
                4,
                "Horsehead Bookends",
                "bookends-boxes-clocks",
                60,
                20,
                "bookends horses cast-iron",
            ),
            (12, "Tiffany Lamp", "lamps", 250, 50, "table-lamps tiffany-style"),
            (10, "Tall Jet", "fountains", 900, 160, "fountains bronze all-year"),
            (10, "Moth Bowl", "vases-bowls-pots", 150, 30, "vases glass blue"),
            (1, "Resting Greyhound", "animals", 300, 40, "sculptures dogs marble"),
            (1, "Nude Horse Rider", "animals", 300, 40, "sculptures horses bronze"),
        ):
            make_pieces(
                count,
                name,
                *AttributeValue.objects.filter(slug__in=values.split()).exclude(
                    attribute__slug="kind", slug="glass"
                ),
                category=Category.objects.get(slug=category),
                price=price,
                size_cm=size_cm,
                is_adult=name.startswith("Nude"),
            )
        update_search_vectors(products=Product.objects.all())
        count_pages()

    def answer(self, query: str, **options: bool) -> tuple[str, str, int]:
        answer = read_search(query=query, **options)
        url = answer.target.url if answer.target else ""
        return answer.step.value, url, answer.products.count()

    def test_a_name_or_another_word_opens_its_page(self) -> None:
        for query, url, count in (
            ("horse", "/collection/horses/", 16),
            ("Horses", "/collection/horses/", 16),
            ("stallion", "/collection/horses/", 16),
            ("lamp", "/category/lamps/", 12),
            ("water feature", "/category/fountains/", 10),
            ("greyhound", "/collection/dogs/", 1),
            ("gifts", "/collections/gifts/", 4),
            ("gifts with horses", "/collection/horses/?price=0-200", 16),
            ("horse lover gift", "/collection/horses/?price=0-200", 16),
            ("horse™", "/collection/horses/", 16),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("page", url, count))

    def test_names_together_open_one_page_with_the_rest_as_filters(self) -> None:
        for query, url, count in (
            ("bronze horse", "/collection/horses/?material=bronze", 12),
            (
                "horse statue in bronze",
                "/collection/horses/?material=bronze&kind=sculptures",
                12,
            ),
            ("horse bookends", "/collection/horses/?kind=bookends", 4),
            ("blue vase", "/category/vases-bowls-pots/?colour=blue&kind=vases", 10),
            ("bronze fountain", "/category/fountains/?material=bronze", 10),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("names", url, count))

    def test_a_room_gives_way_to_a_kind_of_piece(self) -> None:
        for query, url, count in (
            ("living room horse", "/collection/living-room/?subject=horses", 12),
            (
                "living room bookends",
                "/category/bookends-boxes-clocks/?kind=bookends",
                4,
            ),
            ("living room fountain", "/category/fountains/", 10),
            ("terrace fountain", "/collection/garden-terrace/?category=fountains", 10),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("names", url, count))

    def test_gifts_gives_way_to_another_page(self) -> None:
        for query, url, count in (
            ("terrace gift", "/collection/garden-terrace/", 10),
            ("horse gift for my wife", "/collection/horses/?price=0-200", 16),
            ("gift for a teacher", "/collections/gifts/", 4),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("names", url, count))

    def test_animals_are_subjects_beside_a_category_that_is_not_theirs(self) -> None:
        found = self.answer("animal bookends")
        url = "/category/bookends-boxes-clocks/?kind=bookends&subject=horses"
        self.assertEqual(found, ("names", url, 4))
        for query in ("animal lamp", "bird bookends", "animal bird bookends"):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("nothing", "", 0))

    def test_a_kind_without_a_page_opens_the_category_that_holds_it(self) -> None:
        entry = SearchEntry.objects.create(name="Book props")
        entry.values.add(AttributeValue.objects.get(slug="bookends"))
        set_search_words(entry=entry, words={"en": ["book prop"]})
        found = self.answer("book prop")
        self.assertEqual(
            found, ("page", "/category/bookends-boxes-clocks/?kind=bookends", 4)
        )

    def test_a_number_with_a_unit_sets_the_price_or_the_size(self) -> None:
        for query, url, count in (
            ("horse under €100", "/collection/horses/?price=0-100", 16),
            ("horses below 50 euro", "", 0),
            ("fountain over 1 m", "/category/fountains/?size=100-", 10),
            ("horse up to 50 cm", "/collection/horses/?size=0-50", 16),
            (
                "bookends 20 cm",
                "/category/bookends-boxes-clocks/?kind=bookends&size=0-20&size=20-30",
                4,
            ),
            ("lamp under €500", "/category/lamps/?price=0-500", 12),
            ("horse max. €99.99", "/collection/horses/?price=0-100", 16),
            ("horse €50-€100", "/collection/horses/?price=50-100", 16),
            ("bronze over €1,000", "", 0),
            (
                "fountain from €500 to €1,000",
                "/category/fountains/?price=500-1000",
                10,
            ),
            ("horse 30-50 cm", "/collection/horses/?size=30-50", 12),
            ("horse 30 x 40 cm", "/collection/horses/?size=30-50", 12),
            (
                "gifts with horses up to €100",
                "/collection/horses/?price=0-100",
                16,
            ),
        ):
            with self.subTest(query=query):
                _, opened, found = self.answer(query)
                self.assertEqual((opened, found), (url, count))

    def test_an_upper_limit_without_a_unit_is_a_price(self) -> None:
        small = {"size": ["0-50"]}
        for query, measures, text in (
            ("horse under 100", {"price": ["0-100"]}, "horse"),
            ("lamp max. 250", {"price": ["0-250"]}, "lamp"),
            ("vase 100 or less", {"price": ["0-100"]}, "vase"),
            ("horse under 50 cm", small, "horse"),
            ("horse under 50 cm below 200", small | {"price": ["0-200"]}, "horse"),
            ("horse under 5000", {"price": ["0-5000"]}, "horse"),
            ("horse under 100 for €50", {"price": ["0-50"]}, "horse under 100 for"),
            ("horse over 1000", {}, "horse over 1000"),
            ("statue under 12 inches", {}, "statue under 12 inches"),
            ("statue under 5 kg", {}, "statue under 5 kg"),
            ("1950 car", {}, "1950 car"),
            ("clock under glass", {}, "clock under glass"),
        ):
            with self.subTest(query=query):
                self.assertEqual(read_measures(query=query), (measures, text))

    def test_the_name_of_a_page_goes_before_the_price_in_it(self) -> None:
        for query in ("Gifts €50 to €100", "gifts from €50 to €100"):
            with self.subTest(query=query):
                step, url, _ = self.answer(query)
                self.assertEqual((step, url), ("page", "/collection/gifts-50-to-100/"))

    def test_a_row_of_numbers_is_read_at_once(self) -> None:
        for query in ("1 x " * 250, "€1 " * 330, "1,000." * 160, "9" * 1000):
            with self.subTest(query=query[:8]):
                started = perf_counter()
                read_measures(query=query)
                self.assertLess(perf_counter() - started, 0.5)

    def test_other_words_are_looked_for_in_the_pieces(self) -> None:
        for query, count in (
            ("galloping", 12),
            ("moth", 10),
            ("galloping horse", 12),
            ("horsehead", 4),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("pieces", "", count))

    def test_a_misspelt_word_is_read_as_the_closest_known_one(self) -> None:
        answer: Any = read_search(query="bronse horse")
        self.assertEqual(answer.step, SearchStep.SPELLING)
        self.assertEqual((answer.read_as, answer.misspelt), ("bronze horse", "bronse"))
        self.assertEqual(answer.target.url, "/collection/horses/?material=bronze")
        self.assertEqual(
            self.answer("bronse horse", is_literal=True), ("nothing", "", 0)
        )
        for query, read_as in (
            ("hirse", "horse"),
            ("horze ™™", "horse ™™"),
            ("orse", ""),
            ("tablelamp", "table lamp"),
            ("bronze waterfeature", "bronze water feature"),
        ):
            with self.subTest(query=query):
                self.assertEqual(read_search(query=query).read_as, read_as)

    def test_signs_without_a_letter_or_digit_find_nothing(self) -> None:
        for query in ("™™", "№№", "ⓗⓞⓡⓢⓔ", "?!"):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("nothing", "", 0))
                found = suggest(query=query)
                self.assertEqual((found.pages, found.products), ([], []))

    def test_what_the_shop_does_not_have_leads_to_what_comes_closest(self) -> None:
        for query in ("chandelier", "chandeleir"):
            with self.subTest(query=query):
                answer = read_search(query=query)
                self.assertEqual(answer.step, SearchStep.NOTHING)
                self.assertEqual([page.name for page in answer.nearest], ["Lamps"])
                pieces = list_nearest_products(targets=answer.nearest)
                self.assertEqual(len(pieces), 4)
        self.assertEqual(read_search(query="asdfgh").nearest, [])

    def test_a_word_for_something_absent_counts_only_as_it_is_written(self) -> None:
        plaques = make_pieces(
            10, "Hand-Painted Plaque", category=Category.objects.get(slug="wall-decor")
        )
        plaques += make_pieces(2, "Marble Bust", category=plaques[0].category)
        update_search_vectors(products=Product.objects.all())
        count_pages()
        answer = read_search(query="painting")
        self.assertEqual(answer.step, SearchStep.NOTHING)
        self.assertEqual([page.name for page in answer.nearest], ["Wall decor"])
        for query, step, count in (
            ("painted", "pieces", 10),
            ("Mars", "nothing", 0),
            ("marb", "pieces", 3),
        ):
            with self.subTest(query=query):
                found, _, total = self.answer(query)
                self.assertEqual((found, total), (step, count))

    def test_a_word_about_an_order_leads_to_its_help_page(self) -> None:
        make_piece("Bowl with a Border")
        update_search_vectors(products=Product.objects.all())
        for query, name in (
            ("shipping", "Delivery"),
            ("refund", "Returns"),
            ("where is my order", "Questions & answers"),
            ("how to clean bronze", "Questions & answers"),
        ):
            with self.subTest(query=query):
                answer: Any = read_search(query=query)
                self.assertEqual(answer.help.name, name)
                self.assertEqual(answer.step, SearchStep.NOTHING)
        self.assertIsNone(read_search(query="horse").help)

    def test_a_word_about_an_order_is_not_taken_for_a_misspelt_one(self) -> None:
        make_pieces(3, "Bull Fight", category=Category.objects.get(slug="animals"))
        update_search_vectors(products=Product.objects.all())
        answer: Any = read_search(query="freight")
        self.assertEqual((answer.step, answer.read_as), (SearchStep.NOTHING, ""))
        self.assertEqual(answer.help.name, "Delivery")
        self.assertEqual(read_search(query="figth").read_as, "fight")

    def test_a_seated_piece_is_found_as_a_sitting_one(self) -> None:
        make_piece("Seated Faun")
        make_piece("Reclining Faun")
        update_search_vectors(products=Product.objects.all())
        for query in ("sitting faun", "seated faun", "lying faun", "reclining faun"):
            with self.subTest(query=query):
                self.assertEqual(self.answer(query), ("pieces", "", 1))

    def test_words_that_not_every_piece_of_the_page_answers_to_are_named(self) -> None:
        animals = Category.objects.get(slug="animals")
        value = AttributeValue.objects.get(slug="pigs-goats-donkeys")
        make_pieces(3, "Donkey", value, category=animals)
        make_pieces(30, "Pig in Boots", value, category=animals)
        update_search_vectors(products=Product.objects.all())
        for query, telling in (
            ("donkey", ["donkey"]),
            ("pig", []),
            ("greyhound", ["greyhound"]),
            ("horse", []),
            ("bronze horse", []),
        ):
            with self.subTest(query=query):
                self.assertEqual(read_search(query=query).telling, telling)

    def test_adult_and_unpublished_pieces_are_never_found(self) -> None:
        self.assertEqual(self.answer("nude horse rider")[2], 0)
        found = Product.objects.filter(name__startswith="Resting")
        self.assertEqual(self.answer("resting greyhound")[2], 1)
        found.update(is_published=False)
        self.assertEqual(self.answer("resting greyhound")[2], 0)

    def test_equal_matches_come_by_tier(self) -> None:
        last, first = Product.objects.filter(name__startswith="Moth")[:2]
        Product.objects.filter(pk=last.pk).update(tier=Product.Tier.LAST)
        Product.objects.filter(pk=first.pk).update(tier=Product.Tier.FIRST)
        found = read_search(query="moth").products
        ranked = list(found.order_by(*SEARCH_SORTS[SEARCH_DEFAULT_SORT]))
        self.assertEqual((ranked[0], ranked[-1]), (first, last))

    def test_a_search_in_progress_suggests_pages_and_pieces(self) -> None:
        for query, pages, total in (
            ("hor", ["Horses", "Horses: Bookends"], 16),
            ("horse b", ["Horses: Bookends", "Horses: Bronze"], 16),
            ("bronze h", ["Horses: Bronze"], 12),
            ("tiff", ["Tiffany style"], 12),
            ("gallo", [], 12),
            ("vase v", ["Vases"], 10),
            ("horse gifts", ["Gifts with horses"], 16),
        ):
            with self.subTest(query=query):
                found = suggest(query=query)
                names = [link.name for link in found.pages]
                self.assertEqual(names[: len(pages)], pages)
                self.assertEqual(len(names), len(set(names)))
                self.assertEqual((found.total, found.is_nearest), (total, False))
                self.assertLessEqual(len(found.products), 5)

    def test_suggestions_count_the_pieces_in_stock(self) -> None:
        horses = Product.objects.filter(name__startswith="Galloping")
        sell_out(horses[0])
        self.assertEqual(suggest(query="gallo").total, 11)
        sell_out(*horses[1:])
        found = suggest(query="gallo")
        self.assertEqual((found.total, found.is_nearest), (0, False))
        self.assertTrue(found.products)

    def test_a_limit_stays_in_words_that_open_other_pieces_without_it(self) -> None:
        for query, is_literal, is_separable in (
            ("living room horse 20 cm", True, False),
            ("living room horse 20 cm", False, True),
            ("horse 20 cm", True, True),
            ("galloping under €50", False, True),
        ):
            with self.subTest(query=query, is_literal=is_literal):
                answer = read_search(query=query, is_literal=is_literal)
                self.assertEqual(answer.is_separable, is_separable)

    def test_suggestions_say_when_nothing_fits_a_limit(self) -> None:
        for query in ("galloping under €1", "gallopping under €1"):
            with self.subTest(query=query):
                found = suggest(query=query)
                self.assertTrue(found.is_nearest)
                self.assertEqual((found.products, found.misspelt), ([], ""))

    def test_suggestions_are_never_empty_handed_for_a_known_word(self) -> None:
        nearest = suggest(query="chandelier")
        self.assertTrue(nearest.is_nearest)
        self.assertEqual([link.name for link in nearest.pages], ["Lamps"])
        self.assertEqual(len(nearest.products), 4)
        spelled = suggest(query="bronse")
        self.assertEqual((spelled.read_as, spelled.misspelt), ("bronze", "bronse"))
        self.assertEqual(spelled.pages[0].name, "Bronze")
        help_page: Any = suggest(query="deliv").help
        self.assertEqual(help_page.name, "Delivery")


class SeedCommandTests(TestCase):
    """Two index pages, three collections and three search entries."""

    def setUp(self) -> None:
        self.sculptures = make_category("Sculptures")
        self.subject = make_filter("Subject", "Horses")["horses"]
        self.pony, self.hidden = make_piece("Pony"), make_piece("Hidden")
        self.room = Room.objects.create(
            title="horses", product=self.pony, pin_left=50, pin_top=50
        )

    def seed(self, command: str, *arguments: str, content: Any = None) -> str:
        """Run a seed command on content, or on the small file it has here."""
        name, usual = {
            "seed_collections": ("COLLECTIONS", SMALL_COLLECTIONS),
            "seed_search_words": ("ENTRIES", SMALL_ENTRIES),
        }[command]
        content = content or usual
        out = StringIO()
        with TemporaryDirectory() as folder:
            path = Path(folder, "seed.json")
            path.write_text(json.dumps(content), "utf-8")
            with mock.patch(f"discovery.management.commands.{command}.{name}", path):
                call_command(command, *arguments, stdout=out)
        return out.getvalue()

    def test_the_file_makes_index_pages_and_collections(self) -> None:
        output = self.seed("seed_collections")
        self.assertIn("Collections written: 3.", output)
        self.assertIn("Not in the catalogue: no-such-piece.", output)
        self.assertIn(
            "Too few pieces in stock for the menus: Horses, Gifts with horses", output
        )
        horses = Collection.objects.get(slug="horses")
        gifts = CollectionGroup.objects.get(slug="gifts")
        small = Collection.objects.get(slug="small-gifts")
        subjects = CollectionGroup.objects.get(attribute=self.subject.attribute)
        self.assertEqual(horses.group, subjects)
        self.assertEqual(list(horses.products.all()), [self.pony])
        self.assertEqual(list(horses.lines.get().values.all()), [self.subject])
        self.assertEqual(list(horses.listed_in.all()), [self.sculptures])
        self.assertEqual(gifts.listed_collection, small)
        line = small.lines.get()
        self.assertEqual(list(line.categories.all()), [self.sculptures])
        self.assertEqual(
            (line.price_from, line.price_below, line.size_from_cm, line.size_below_cm),
            (20, 200, None, 30),
        )
        self.assertTrue(line.is_in_stock and line.is_parcel and small.is_in_menu)
        self.assertEqual(
            get_page_url(page=Collection.objects.get(slug="gifts-with-horses")),
            f"{get_page_url(page=horses)}?price=0-200",
        )
        self.hidden.refresh_from_db()
        self.room.refresh_from_db()
        self.assertTrue(self.hidden.is_out_of_collections)
        self.assertEqual(self.room.collection, horses)

    def test_a_collection_that_exists_stays_unless_update_says_otherwise(self) -> None:
        self.seed("seed_collections")
        horses = Collection.objects.get(slug="horses")
        horses.name, horses.menu_line = "Ponies", "By hand"
        horses.save()
        horses.lines.all().delete()
        own = make_collection("Own", [self.sculptures])
        self.assertIn("Collections written: 0.", self.seed("seed_collections"))
        horses.refresh_from_db()
        self.assertEqual((horses.name, horses.lines.count()), ("Ponies", 0))
        self.assertIn(
            "Collections written: 3.", self.seed("seed_collections", "--update")
        )
        horses.refresh_from_db()
        self.assertEqual((horses.name, horses.menu_line), ("Horses", ""))
        self.assertEqual((horses.lines.count(), own.lines.count()), (1, 1))

    def test_update_settles_what_an_index_page_lists(self) -> None:
        self.seed("seed_collections")
        gifts = CollectionGroup.objects.get(slug="gifts")
        gifts.listed_collection = Collection.objects.get(slug="horses")
        gifts.save()
        for arguments, listed in (((), "horses"), (("--update",), "small-gifts")):
            with self.subTest(arguments=arguments):
                self.seed("seed_collections", *arguments)
                gifts.refresh_from_db()
                self.assertEqual(str(gifts.listed_collection.slug), listed)

    def test_a_wrong_link_between_collections_stops_the_seed(self) -> None:
        for place, change, message in (
            (0, {"group": "subjcet"}, "subjcet"),
            (
                0,
                {"opens_collection": "gifts-with-horses"},
                "while a collection leads to it",
            ),
            (0, {"parent": "small-gifts"}, "to a collection under it"),
        ):
            with self.subTest(change=change):
                rows = deepcopy(SMALL_COLLECTIONS)
                rows["collections"][1]["parent"] = "horses"
                rows["collections"][place].update(change)
                with self.assertRaisesMessage(CommandError, message):
                    self.seed("seed_collections", content=rows)
                self.assertEqual(Collection.objects.count(), 0)

    def test_a_link_can_be_turned_round(self) -> None:
        self.seed("seed_collections")
        rows = deepcopy(SMALL_COLLECTIONS)
        horses, _, gifts = rows["collections"]
        horses["opens_collection"] = "gifts-with-horses"
        del gifts["opens_collection"]
        self.seed("seed_collections", "--update", content=rows)
        opened = Collection.objects.get(slug="horses").opens_collection
        self.assertEqual(getattr(opened, "slug", ""), "gifts-with-horses")

    def test_a_page_that_the_shop_lacks_stops_the_seed(self) -> None:
        self.sculptures.delete()
        with self.assertRaisesMessage(CommandError, "sculptures"):
            self.seed("seed_collections")
        self.assertEqual(CollectionGroup.objects.count(), 0)

    def test_the_file_makes_search_entries_and_keeps_changed_ones(self) -> None:
        self.assertIn("written: 3.", self.seed("seed_search_words"))
        entry = SearchEntry.objects.get(name="Sculptures")
        self.assertEqual(entry.category, self.sculptures)
        self.assertEqual(
            set(entry.words.values_list("language", "text")),
            {("en", "statue"), ("de", "Skulptur")},
        )
        portraits = SearchEntry.objects.get(name="Portraits")
        self.assertEqual(list(portraits.nearest.all()), [entry])
        entry.words.all().delete()
        self.assertIn("written: 0.", self.seed("seed_search_words"))
        self.assertEqual(entry.words.count(), 0)
        self.assertIn("written: 3.", self.seed("seed_search_words", "--update"))
        self.assertEqual(entry.words.count(), 2)


class SeedFilesTests(SimpleTestCase):
    def setUp(self) -> None:
        structure = json.loads(STRUCTURE.read_text("utf-8"))
        self.categories = {row["slug"]: row for row in structure["categories"]}
        self.categories |= {
            row["slug"]: row
            for theme in structure["categories"]
            for row in theme["subcategories"]
        }
        self.values = {
            row["slug"]: {value["slug"] for value in row["values"]}
            for row in structure["attributes"]
        }
        listed = json.loads(COLLECTIONS.read_text("utf-8"))
        self.groups = {row["slug"]: row for row in listed["groups"]}
        self.collections = {row["slug"]: row for row in listed["collections"]}
        self.assertEqual(len(self.collections), len(listed["collections"]))
        self.entries = json.loads(ENTRIES.read_text("utf-8"))["entries"]

    def assert_values_exist(self, row: dict[str, Any], *others: str) -> None:
        for key in row.keys() - set(others):
            self.assertLessEqual(set(row[key]), self.values[key])

    def test_a_collection_names_what_the_shop_seeds(self) -> None:
        limits = ("price_eur", "size_cm", "in_stock", "parcel", "category")
        for slug, row in self.collections.items():
            with self.subTest(collection=slug):
                self.assertTrue(row["lines"])
                for line in row["lines"]:
                    self.assert_values_exist(line, *limits)
                    self.assertLessEqual(
                        set(line.get("category", [])), set(self.categories)
                    )
                self.assertLessEqual(
                    set(row.get("listed_in", [])), set(self.categories)
                )
                for key, rows in (
                    ("group", self.groups),
                    ("theme", self.categories),
                    ("opens_category", self.categories),
                    ("opens_collection", self.collections),
                    ("parent", self.collections),
                ):
                    self.assertIn(row.get(key, next(iter(rows))), rows)

    def test_every_value_of_a_filter_with_an_index_page_has_a_collection(self) -> None:
        for slug, group in self.groups.items():
            if "filter" not in group:
                continue
            shown = {
                value
                for row in self.collections.values()
                if row.get("group") == slug
                for line in row["lines"]
                for value in line.get(group["filter"], [])
            }
            with self.subTest(group=slug):
                self.assertEqual(shown, self.values[group["filter"]])

    def test_the_collections_of_a_section_stand_together(self) -> None:
        for slug in self.groups:
            sections = [
                name
                for name, _ in groupby(
                    row.get("section", "")
                    for row in self.collections.values()
                    if row.get("group") == slug
                )
            ]
            with self.subTest(group=slug):
                self.assertEqual(len(sections), len(set(sections)))

    def test_a_search_entry_names_what_the_shop_seeds(self) -> None:
        names = {row["name"] for row in self.entries}
        self.assertEqual(len(names), len(self.entries))
        for row in self.entries:
            with self.subTest(entry=row["name"]):
                self.assert_values_exist(row, *OTHER_KEYS)
                self.assertLessEqual(set(row.get("nearest", [])), names)
                for key, rows in (
                    ("category", self.categories),
                    ("collection", self.collections),
                    ("group", self.groups),
                ):
                    self.assertIn(row.get(key, next(iter(rows))), rows)
                self.assertTrue("category" in row or "kind" not in row)

    def test_a_word_belongs_to_one_entry(self) -> None:
        owners = defaultdict(set)
        for row in self.entries:
            for language, words in row.get("words", {}).items():
                for word in words:
                    self.assertLessEqual(len(word), 100)
                    owners[language, search_key(word)].add(row["name"])
        self.assertEqual({k: v for k, v in owners.items() if len(v) > 1}, {})


@page_settings
class DiscoveryAdminTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(
            User.objects.create_superuser("staff", "staff@example.com", "x")
        )
        keep_in_stock()
        self.lamps = make_category("Lamps")
        self.glass = make_filter("Material", "Glass")["glass"]
        self.entry = SearchEntry.objects.create(name="Lamps", category=self.lamps)
        set_search_words(entry=self.entry, words={"en": ["lamp"], "de": ["Leuchte"]})

    def save_entry(self, **data: str) -> Any:
        url = reverse("admin:catalog_searchentry_change", args=[self.entry.pk])
        return self.client.post(
            url, {"name": "Lamps", "category": self.lamps.pk, **data}
        )

    def test_the_words_of_an_entry_stand_one_to_a_line_for_each_language(self) -> None:
        self.client.get(reverse("admin:catalog_searchentry_changelist"))
        page = self.client.get(
            reverse("admin:catalog_searchentry_change", args=[self.entry.pk])
        )
        form = page.context["adminform"].form
        self.assertEqual(form.initial["words_en"], "lamp")
        self.assertEqual(form.initial["words_de"], "Leuchte")
        words = "table light\r\n  Desk   light\r\n\r\ntable lights"
        self.assertRedirects(
            self.save_entry(words_en=words, words_de="Leuchte"),
            reverse("admin:catalog_searchentry_changelist"),
        )
        self.assertEqual(
            list(self.entry.words.values_list("language", "text")),
            [("en", "table light"), ("en", "Desk light"), ("de", "Leuchte")],
        )

    def test_a_word_of_another_entry_and_a_long_line_are_refused(self) -> None:
        other = SearchEntry.objects.create(name="Lanterns")
        set_search_words(entry=other, words={"en": ["lantern"]})
        for words, message in (
            ("lamp\nLanterns", "Lanterns"),
            ("x" * 101, "at most 100 characters"),
        ):
            with self.subTest(words=words):
                page = self.save_entry(words_en=words)
                self.assertEqual(page.status_code, 200)
                self.assertContains(page, message)
                self.assertEqual(self.entry.words.count(), 2)

    def collection_data(self, **data: Any) -> dict[str, Any]:
        return {
            "name": "Glass lamps",
            "slug": "glass-lamps",
            "is_published": "on",
            "sortable_order": 0,
            "lines-TOTAL_FORMS": 1,
            "lines-INITIAL_FORMS": 0,
            "lines-0-sortable_order": 0,
            "collectionproduct_set-TOTAL_FORMS": 0,
            "collectionproduct_set-INITIAL_FORMS": 0,
            **data,
        }

    def test_saving_a_collection_counts_its_pieces_at_once(self) -> None:
        make_pieces(10, "Lamp", self.glass, category=self.lamps)
        url = reverse("admin:catalog_collection_add")
        self.assertEqual(self.client.get(url).status_code, 200)
        data = self.collection_data(
            **{"lines-0-categories": [self.lamps.pk], "lines-0-values": [self.glass.pk]}
        )
        page = self.client.post(url, data, follow=True)
        self.assertContains(
            page, "Glass lamps: 10 pieces in stock, enough for the menus."
        )
        collection = Collection.objects.get()
        self.assertTrue(collection.is_open)
        change = reverse("admin:catalog_collection_change", args=[collection.pk])
        self.assertContains(self.client.get(change), "Glass lamps")

    def test_collections_that_lead_or_belong_in_a_circle_are_refused(self) -> None:
        wide = make_collection("Lights", [self.lamps])
        narrow = make_collection("Glass lights", [self.glass], parent=wide)
        entry = make_collection("Gifts of light", opens_collection=wide)
        for page, field, value, error in (
            (wide, "parent", wide.pk, CollectionCycleError),
            (wide, "parent", narrow.pk, CollectionCycleError),
            (narrow, "opens_collection", narrow.pk, CollectionTargetError),
            (narrow, "opens_collection", entry.pk, CollectionTargetError),
            (wide, "opens_category", self.lamps.pk, CollectionTargetError),
        ):
            with self.subTest(page=page.name, field=field, value=value):
                url = reverse("admin:catalog_collection_change", args=[page.pk])
                data = self.collection_data(
                    **{"slug": page.slug, "lines-TOTAL_FORMS": 0, field: value}
                )
                answer = self.client.post(url, data)
                self.assertEqual(answer.status_code, 200)
                errors = answer.context["adminform"].form.errors
                self.assertEqual(list(errors), [field])
                code = errors.as_data()[field][0].code
                self.assertEqual(code, error.code)
        url = reverse("admin:catalog_collection_change", args=[narrow.pk])
        data = self.collection_data(
            **{"slug": narrow.slug, "lines-TOTAL_FORMS": 0, "opens_collection": wide.pk}
        )
        self.assertEqual(self.client.post(url, data).status_code, 302)
        narrow.refresh_from_db()
        self.assertEqual(narrow.opens_collection, wide)

    def test_a_line_that_names_nothing_is_refused(self) -> None:
        url = reverse("admin:catalog_collection_add")
        data = self.collection_data(**{"lines-0-sortable_order": 1})
        page = self.client.post(url, data)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, EmptyCollectionLineError.message)
        self.assertEqual(Collection.objects.count(), 0)

    def test_an_index_page_of_a_filter_brings_a_page_for_each_value(self) -> None:
        lamp = make_piece("Reading Light", self.glass, category=self.lamps)
        update_search_vectors(products=Product.objects.all())
        holding = Product.objects.filter(
            search_vector=text_query(words=["glass"], is_typing=False)
        )
        self.assertEqual(list(holding), [])
        self.client.post(
            reverse("admin:catalog_collectiongroup_add"),
            {
                "name": "By material",
                "slug": "material",
                "attribute": self.glass.attribute_id,
                "sortable_order": 0,
                "collections-TOTAL_FORMS": 0,
                "collections-INITIAL_FORMS": 0,
            },
        )
        page = Collection.objects.get()
        self.assertEqual((page.name, str(page.group)), ("Glass", "By material"))
        self.assertEqual(get_collection_product_ids(collection=page), [lamp.pk])
        self.assertEqual(list(holding.all()), [lamp])

    def test_an_index_page_lists_its_collections(self) -> None:
        group = CollectionGroup.objects.create(name="By room", slug="by-room")
        make_collection("Study & desk", [self.lamps], group=group)
        self.client.get(reverse("admin:catalog_collectiongroup_changelist"))
        page = self.client.get(
            reverse("admin:catalog_collectiongroup_change", args=[group.pk])
        )
        self.assertContains(page, "Study &amp; desk")
        self.assertContains(page, "/collections/by-room/")


class StoriesInTheShopTests(TestCase):
    """What the stories and the shop know of each other."""

    @classmethod
    def setUpTestData(cls) -> None:
        keep_in_stock()
        cls.bronze = make_filter("Material", "Bronze")["bronze"]
        cls.small = make_piece("Small Heron", cls.bronze, size_cm=30, price=90)
        cls.tall = make_piece("Tall Heron", cls.bronze, size_cm=80, price=900)
        cls.vase = make_piece("Glass Vase", size_cm=20)
        cls.page = make_collection("Bronze", [cls.bronze], stock_count=2)

    def row(self, **attrs: Any) -> dict[str, Any]:
        values = {"page": "collection", "page_id": self.page.pk}
        return {"type": "pieceRow", "attrs": values | attrs}

    def pieces(self, node: dict[str, Any]) -> list[Product]:
        body = {"type": "doc", "content": [node]}
        mentions = get_mentions(document=body)
        whole: dict[str, Any] = {"heading": "", "line": "", "ids": [], "page": ""}
        whole |= {"page_id": None}
        whole |= {"material": None, "height": None, "price": None, "count": 4}
        row = get_piece_row(
            attrs=whole | node["attrs"], parts=get_story_parts(mentions=mentions)
        )
        return [piece.product for piece in row.pieces]

    def test_a_row_shows_what_fits_its_rule_and_is_in_stock(self) -> None:
        self.assertCountEqual(self.pieces(self.row()), [self.small, self.tall])
        self.assertEqual(self.pieces(self.row(height=30)), [self.small])
        self.assertEqual(self.pieces(self.row(price=100)), [self.small])
        self.assertEqual(self.pieces(self.row(height=20)), [])
        sell_out(self.small)
        self.assertEqual(self.pieces(self.row()), [self.tall])

    def test_a_row_of_chosen_pieces_keeps_its_order_and_the_sold_ones(self) -> None:
        sell_out(self.tall)
        ids = [self.tall.pk, self.vase.pk]
        row = {"type": "pieceRow", "attrs": {"ids": ids}}
        self.assertEqual(self.pieces(row), [self.tall, self.vase])

    def test_a_chosen_piece_that_the_shop_gave_up_leaves_its_row(self) -> None:
        Product.objects.filter(pk=self.vase.pk).update(is_published=False)
        row = {"type": "pieceRow", "attrs": {"ids": [self.vase.pk, self.tall.pk]}}
        self.assertEqual(self.pieces(row), [self.tall])

    def test_a_row_keeps_to_the_rule_of_the_page_that_it_names(self) -> None:
        cheap = make_collection("Bronze under 200", opens_collection=self.page)
        add_line(cheap, self.bronze, price_below=200)
        for stock, shown in ((1, [self.small]), (0, [])):
            with self.subTest(stock=stock):
                Collection.objects.filter(pk=cheap.pk).update(stock_count=stock)
                self.assertEqual(self.pieces(self.row(page_id=cheap.pk)), shown)
                key = ("collection", cheap.pk)
                page = get_story_pages(keys=[key])[key]
                self.assertEqual((page.page, page.stock_count), (cheap, stock))
                self.assertEqual(page.url, "/collection/bronze/?price=0-200")
            sell_out(self.small)

    def test_a_piece_no_longer_sold_keeps_its_name(self) -> None:
        body = {
            "type": "doc",
            "content": [paragraph(link("a vase", "piece", self.vase.pk))],
        }
        Product.objects.filter(pk=self.vase.pk).update(is_published=False)
        parts = get_story_parts(mentions=get_mentions(document=body))
        self.assertEqual(parts.pieces[self.vase.pk].state, PieceState.GONE)
        self.assertEqual(parts.pieces[self.vase.pk].product.name, "Glass Vase")

    def test_a_page_lists_the_stories_that_link_to_it(self) -> None:
        about = make_story("Wax", paragraph(link("Bronze", "collection", self.page.pk)))
        make_story("Glass", paragraph("Nothing here."))
        self.assertEqual(list_page_stories(page=self.page), [about])
        entry = make_collection("Bronzes", opens_collection=self.page)
        other = make_story("Two", paragraph(link("Bronzes", "collection", entry.pk)))
        self.assertEqual(list_page_stories(page=self.page), [other, about])

    def test_a_piece_shows_one_story_beside_each_fact(self) -> None:
        words = paragraph(link("Bronze", "collection", self.page.pk))
        care: dict[str, Any] = {"fact": "care", "question": "How do I clean it?"}
        page = {"kind": "collection", "id": self.page.pk, "is_about": True}
        make_story("Wax", words, pages=[{**page, "is_on_pieces": True}], **care)
        make_story("Of the page alone", words, **care)
        make_story("Hidden", words)
        named = make_story(
            "Heron", paragraph(link("this one", "piece", self.tall.pk)), **care
        )
        found = list_piece_stories(product=self.small)
        self.assertEqual([row.post.title for row in found], ["Wax"])
        self.assertEqual(found[0].question, "How do I clean it?")
        found = list_piece_stories(product=self.tall)
        self.assertEqual([row.post for row in found], [named])
        self.assertEqual(list_piece_stories(product=self.vase), [])

    def test_the_index_holds_each_page_once_with_its_newest_stories(self) -> None:
        words = paragraph(link("Bronze", "collection", self.page.pk))
        posts = [make_story(f"Story {number}", words) for number in range(6)]
        (subject,) = list_subjects()
        self.assertEqual(subject.page.name, "Bronze")
        self.assertEqual(subject.stories, posts[:0:-1])

    def test_the_closing_wall_shows_no_piece_twice(self) -> None:
        other = make_collection("Herons", [self.bronze], stock_count=2)
        for piece in (self.small, self.tall):
            make_cutout(piece)
        words = paragraph(
            link("Bronze", "collection", self.page.pk),
            " and ",
            link("herons", "collection", other.pk),
        )
        keys = list_page_keys(posts=[make_story("Wax", words)])
        crowd = list_crowd(keys=keys)
        self.assertEqual([row.page.name for row in crowd], ["Bronze", "Herons"])
        shown = {row.cutout.product_id for row in crowd if row.cutout}
        self.assertEqual(shown, {self.small.pk, self.tall.pk})

    def test_other_stories_fill_the_wall_that_a_young_topic_leaves_empty(self) -> None:
        make_cutout(self.small)
        own = make_story("Wax", paragraph(link("Bronze", "collection", self.page.pk)))
        glass = make_collection("Glass", stock_count=1)
        make_story("Glass", paragraph(link("glass", "collection", glass.pk)))
        empty = make_collection("Marble")
        make_story("Marble", paragraph(link("marble", "collection", empty.pk)))
        keys = list_page_keys(posts=[own])
        crowd = list_crowd(keys=keys, more=list_posts())
        self.assertEqual([row.page.name for row in crowd], ["Bronze", "Glass"])
        self.assertIsNone(crowd[1].cutout)
        self.assertEqual(len(list_crowd(keys=keys, more=list_posts(), limit=1)), 1)

    def test_pieces_for_the_wall_are_cut_out_once(self) -> None:
        make_story("Wax", paragraph(link("Bronze", "collection", self.page.pk)))
        make_cutout(self.tall)
        with mock.patch("discovery.services.stories.cut_piece") as cut_piece:
            self.assertEqual(prepare_crowds(), 1)
        cut_piece.assert_called_once_with(product=self.small, cut="usual")

    def test_pieces_in_the_rows_of_a_story_are_cut_out_once(self) -> None:
        low = make_piece("Low Heron", self.bronze, size_cm=10, price=50)
        chosen = {"type": "pieceRow", "attrs": {"ids": [self.vase.pk, self.tall.pk]}}
        words = paragraph("Words.")
        story: dict[str, Any] = {"opening": "piece", "piece": self.small.pk}
        make_story("Herons", words, chosen, self.row(count=3, price=100), **story)
        put_offline(make_story("Offline", words, self.row(price=100)))
        make_cutout(self.tall)
        make_cutout(self.vase, is_rough=True)
        with mock.patch("discovery.services.stories.cut_piece") as cut_piece:
            self.assertEqual(prepare_rows(), 1)
            cut_piece.assert_called_once_with(product=low, cut="usual")
            make_cutout(low)
            self.assertEqual(prepare_rows(), 0)

    def test_the_closest_stories_are_read_next(self) -> None:
        words = paragraph(link("Bronze", "collection", self.page.pk))
        care = make_topic("Care")
        make_story("Oldest", topic=care)
        make_story("Same page", words)
        make_story("Same topic", topic=care)
        make_story("Newest")
        post = make_story("Wax", words, topic=care)
        keys = list_page_keys(posts=[post])
        following = list_next_stories(post=post, keys=keys, limit=4)
        found = [row.title for row in following]
        self.assertEqual(found, ["Same page", "Same topic", "Oldest", "Newest"])

    def test_a_list_shows_the_piece_the_photo_or_the_title(self) -> None:
        cut = make_story("One", opening="piece", piece=self.small.pk)
        uncut = make_story("Two", opening="piece", piece=self.vase.pk)
        words = make_story("Three")
        make_cutout(self.small)
        cards = list_story_cards(posts=[cut, uncut, words])
        self.assertEqual([card.kind for card in cards], ["piece", "words", "words"])
        self.assertEqual(cards[0].line, "One in one line.")

    def test_a_link_is_found_by_part_of_a_name_or_a_sku(self) -> None:
        make_story("How herons are cast")
        kinds = {"page", "piece", "story"}
        found = find_targets(query="heron tall", kinds=kinds)
        self.assertEqual([row.product for row in found.pieces], [self.tall])
        found = find_targets(query="small-h", kinds=kinds)
        self.assertEqual([row.product for row in found.pieces], [self.small])
        found = find_targets(query="heron", kinds=kinds)
        self.assertEqual((found.piece_count, found.story_count), (2, 1))
        found = find_targets(query="bron", kinds=kinds)
        self.assertEqual([page.name for page in found.pages], ["Bronze"])
        bowl, owl = make_piece("Porcelain Bowl"), make_piece("Owl (10%)")
        for query, pieces in (("owl", [owl]), ("bowl", [bowl]), ("(10%) owl", [owl])):
            with self.subTest(query=query):
                found = find_targets(query=query, kinds=kinds)
                self.assertEqual([row.product for row in found.pieces], pieces)
        Product.objects.filter(pk=self.vase.pk).update(is_adult=True)
        self.assertEqual(find_targets(query="vase", kinds=kinds).hidden, "Glass Vase")

    def test_readers_see_no_photo_of_an_adult_piece(self) -> None:
        photos = [make_photo(product=piece) for piece in (self.small, self.vase)]
        posts = [
            make_story("Small", opening="photo", photo=photos[0].pk, photo_alt="One"),
            make_story("Vase", opening="photo", photo=photos[1].pk, photo_alt="Two"),
        ]
        for is_adult, kinds in (
            (False, ["photo", "photo"]),
            (True, ["photo", "words"]),
        ):
            with self.subTest(is_adult=is_adult):
                Product.objects.filter(pk=self.vase.pk).update(is_adult=is_adult)
                cards = list_story_cards(posts=list_posts().order_by("pk"))
                self.assertEqual([card.post for card in cards], posts)
                self.assertEqual([card.kind for card in cards], kinds)
                mentions = Mentions(photos={photo.pk for photo in photos})
                parts = get_story_parts(mentions=mentions)
                self.assertEqual(len(parts.photos), 1 if is_adult else 2)

    def test_the_reach_counts_each_piece_once(self) -> None:
        other = make_collection("Herons", [self.bronze], stock_count=2)
        keys = [("collection", self.page.pk), ("collection", other.pk)]
        self.assertEqual(count_reach(keys=keys), 2)

    def test_the_nightly_check_names_what_went_wrong_and_forgets_it(self) -> None:
        post = make_story(
            "Herons",
            paragraph(link("a vase", "piece", self.vase.pk)),
            heading("Which one?"),
            self.row(height=30),
        )
        self.assertEqual(check_stories(), 0)
        sell_out(self.small, self.vase)
        self.assertEqual(check_stories(), 2)
        issues = {row.kind: row for row in PostIssue.objects.all()}
        self.assertEqual(issues["sold_out"].text, "“Glass Vase” is sold out.")
        self.assertEqual(issues["row"].block, 2)
        confirm_story(post=post, version=post.version)
        self.assertEqual(check_stories(), 0)
        self.assertEqual(PostIssue.objects.count(), 2)
        keep_in_stock()
        Product.objects.update(product_type=self.tall.product_type)
        self.assertEqual(check_stories(), 0)
        self.assertFalse(PostIssue.objects.exists())

    def issues(self, post: Post) -> list[str]:
        check_stories(post=post)
        return [row.text for row in post.issues.order_by("block", "pk")]

    def test_the_check_tells_a_deleted_piece_from_an_adult_one(self) -> None:
        vase = {"type": "pieceRow", "attrs": {"ids": [self.vase.pk]}}
        photo = make_photo(product=self.tall)
        shown = {
            "type": "pictures",
            "content": [
                {
                    "type": "photo",
                    "attrs": {"photo": photo.pk, "alt": "A tall bird"},
                    "content": [{"type": "photoTitle"}, {"type": "photoLine"}],
                }
            ],
        }
        post = make_story(
            "Pieces",
            vase,
            shown,
            paragraph("Words."),
            opening="piece",
            piece=self.small.pk,
        )
        self.assertEqual(self.issues(post), [])
        Product.objects.update(is_adult=True)
        self.assertCountEqual(
            self.issues(post),
            [
                "“Small Heron” is marked as adult, so readers do not see it.",
                "“Glass Vase” is marked as adult, so readers do not see it.",
                "A photo of “Tall Heron” does not show: the piece is marked as adult.",
            ],
        )
        Product.objects.update(is_adult=False)
        self.assertEqual(self.issues(post), [])
        for piece in (self.small, self.vase):
            Product.objects.get(pk=piece.pk).delete()
        self.assertCountEqual(
            self.issues(post),
            ["The piece beside the title was deleted.", "A piece was deleted."],
        )

    def test_a_piece_no_longer_beside_the_title_is_not_looked_at(self) -> None:
        sell_out(self.vase)
        for opening, texts in (
            ("piece", ["“Glass Vase” is sold out."]),
            ("words", []),
        ):
            with self.subTest(opening=opening):
                post = make_story("Vases", opening=opening, piece=self.vase.pk)
                self.assertEqual(self.issues(post), texts)

    def test_a_settled_row_speaks_for_no_other_row(self) -> None:
        post = make_story("Rows", paragraph("Words."), self.row(price=20))
        self.assertEqual(len(self.issues(post)), 1)
        confirm_story(post=post, version=post.version)
        for blocks, count in (
            ([paragraph("Words."), paragraph("More."), self.row(price=20)], 0),
            ([paragraph("Words."), self.row(price=30)], 1),
        ):
            with self.subTest(count=count):
                post.refresh_from_db()
                body = {"type": "doc", "content": blocks}
                data = {**get_working_copy(post=post), "body": body}
                save_draft(post=post, data=data, version=post.version, window="x")
                post.refresh_from_db()
                post = publish_story(post=post, version=post.version)
                self.assertEqual(check_stories(post=post), count)

    def test_a_long_link_stops_the_check_on_no_night(self) -> None:
        words = "a very long link " * 20
        post = make_story("Long", paragraph(link(words, "collection", self.page.pk)))
        Collection.objects.update(is_published=False)
        for night in range(3):
            with self.subTest(night=night):
                self.assertEqual(check_stories(), 1)
        self.assertEqual(len(post.issues.get().text), 300)

    def test_a_reported_mistake_stays_until_somebody_looked(self) -> None:
        post = make_story("Herons")
        report_mistake(post=post)
        self.assertEqual(check_stories(), 1)
        confirm_story(post=post, version=post.version)
        self.assertEqual(check_stories(), 0)
        report_mistake(post=post)
        self.assertEqual(check_stories(), 1)

    def test_facts_are_due_again_after_a_year(self) -> None:
        fact = {"text": "It depends.", "source": "", "checked_on": "2020-01-01"}
        post = make_story("Herons", facts=[fact])
        self.assertEqual(check_stories(), 1)
        confirm_story(post=post, version=post.version)
        self.assertEqual(check_stories(), 0)
        post.refresh_from_db()
        self.assertNotIn(post.checked_on, {None, date(2020, 1, 1)})

    def test_a_story_that_is_no_story_yet_names_nothing(self) -> None:
        mentions = get_mentions(document=empty_story()["body"])
        parts = get_story_parts(mentions=mentions)
        self.assertFalse(parts.pages or parts.pieces or parts.photos or parts.stories)
        self.assertEqual(list_story_cards(posts=Post.objects.none()), [])
        self.assertFalse(make_topic().is_listed)


class PagesOfAPieceTests(TestCase):
    """A piece asks which pages hold it, and a page which pieces it holds."""

    @classmethod
    def setUpTestData(cls) -> None:
        supplier = Supplier.objects.create(name="Foundry", slug="foundry")
        ShippingRate.objects.create(
            method=ShippingMethod.objects.create(supplier=supplier, name="Parcel"),
            country="NL",
            max_weight_grams=1000,
            cost_price=4,
            price=5,
            min_delivery_days=2,
            max_delivery_days=4,
        )
        keep_in_stock()
        bronze, glass = make_filter("Material", "Bronze", "Glass").values()
        outdoors = make_filter("Outdoors", "All year")["all-year"]
        garden = make_category("Garden")
        fountains = make_category("Fountains", parent=garden)
        closed = make_category("Closed", parent=garden, is_active=False)
        below = make_category("Below", parent=closed)
        cls.pieces = {
            "whole": make_piece(
                "Whole", bronze, outdoors, price=50, size_cm=30, category=fountains
            ),
            "dear": make_piece("Dear", glass, price=90, size_cm=60, category=garden),
            "bare": make_piece("Bare", price=20),
            "sold out": make_piece("Sold", bronze, size_cm=30, category=garden),
            "heavy": make_piece("Heavy", bronze, category=garden),
            "in a closed category": make_piece("Shut", bronze, category=closed),
            "below a closed category": make_piece("Under", bronze, category=below),
            "without a price": make_product("Priceless", category=garden),
            "adult": make_piece("Adult", bronze, category=garden, is_adult=True),
            "not published": make_piece("Draft", bronze, is_published=False),
            "out of collections": make_piece(
                "Apart", bronze, category=garden, is_out_of_collections=True
            ),
        }
        sell_out(cls.pieces["sold out"])
        ProductVariant.objects.filter(product=cls.pieces["heavy"]).update(
            weight_grams=90_000
        )
        cls.lines: dict[str, tuple[list[Any], dict[str, Any]]] = {
            "nothing": ([], {}),
            "a value": ([bronze], {}),
            "two values of a filter": ([bronze, glass], {}),
            "two filters": ([bronze, outdoors], {}),
            "a theme": ([garden], {}),
            "a subcategory or another": ([fountains, closed], {}),
            "a theme and a value": ([garden, glass], {}),
            "price from": ([], {"price_from": 50}),
            "price below": ([], {"price_below": 50}),
            "size from": ([], {"size_from_cm": 30}),
            "size below": ([], {"size_below_cm": 60}),
            "in stock": ([bronze], {"is_in_stock": True}),
            "a parcel": ([garden], {"is_parcel": True}),
            "everything": (
                [bronze, garden],
                {"price_from": 50, "price_below": 51, "size_from_cm": 30}
                | {"size_below_cm": 31, "is_in_stock": True, "is_parcel": True},
            ),
        }
        cls.pages = {}
        for name, (named, limits) in cls.lines.items():
            page = cls.pages[name] = make_collection(name)
            add_line(page, *named, **limits)
        either = cls.pages["one of two lines"] = make_collection("Two", [glass])
        add_line(either, outdoors)
        pinned = cls.pages["pinned"] = make_collection("Pinned")
        for piece in cls.pieces.values():
            CollectionProduct.objects.create(collection=pinned, product=piece)

    def test_both_get_the_same_answer_for_lines_of_every_kind(self) -> None:
        for name, page in self.pages.items():
            held = set(get_collection_product_ids(collection=page))
            self.assertEqual(bool(held), name != "nothing", name)
            self.assertLess(len(held), len(self.pieces))
            for kind, piece in self.pieces.items():
                with self.subTest(line=name, piece=kind):
                    traits = get_piece_traits(product=piece)
                    self.assertEqual(
                        traits is not None
                        and holds_piece(collection=page, traits=traits),
                        piece.pk in held,
                    )

    def test_both_get_the_same_answer_for_every_category(self) -> None:
        for page in Category.objects.all():
            held = {piece.pk for piece in list_page_products(page=page)}
            for kind, piece in self.pieces.items():
                with self.subTest(page=page.name, piece=kind):
                    traits = get_piece_traits(product=piece)
                    self.assertEqual(
                        traits is not None and page.pk in traits.category_ids,
                        piece.pk in held,
                    )

    def test_every_thing_that_a_line_can_name_is_compared_here(self) -> None:
        kept = {"id", "collection", "sortable_order", "categories", "values"}
        own = {
            field.name
            for field in CollectionLine._meta.get_fields()
            if not field.auto_created and field.name not in kept
        }
        compared = {limit for _, limits in self.lines.values() for limit in limits}
        self.assertEqual(own, compared)
