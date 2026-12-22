from hashlib import md5
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib import admin
from django.core.management import CommandError, call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import User
from catalog.management.commands.seed_catalog import PRODUCTS
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.selectors import (
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    filter_products,
    get_category_branches,
    get_product_facets,
    list_products,
    search_products,
)
from catalog.services import (
    delete_attribute_values,
    set_products_tier,
    update_search_vectors,
)
from catalog.tasks import download_product_image_task
from catalog.testing import make_product
from common.testing import page_settings


class AttributeValueAdminTests(TestCase):
    def test_moving_a_value_to_another_attribute_refreshes_search(self) -> None:
        shown = Attribute.objects.create(name="Material", slug="m", is_filterable=True)
        hidden = Attribute.objects.create(name="Finish", slug="f", is_filterable=False)
        value = AttributeValue.objects.create(attribute=shown, name="Bronze", slug="b")
        product = make_product("Heron")
        ProductAttributeValue.objects.create(product=product, value=value)
        update_search_vectors(products=Product.objects.all())
        model_admin = admin.site.get_model_admin(AttributeValue)
        request = RequestFactory().post("/")
        request.user = User(is_superuser=True)
        for attribute, is_found in ((hidden, False), (shown, True)):
            with self.subTest(attribute=attribute.name):
                value = AttributeValue.objects.get()
                form = model_admin.get_form(request, value)(
                    {
                        "attribute": attribute.pk,
                        "name": value.name,
                        "slug": value.slug,
                        "sortable_order": 0,
                    },
                    instance=value,
                )
                self.assertTrue(form.is_valid(), form.errors)
                model_admin.save_model(
                    request, form.save(commit=False), form, change=True
                )
                product.refresh_from_db()
                self.assertEqual("bronz" in product.search_words, is_found)


class FeaturedOrderTests(TestCase):
    def setUp(self) -> None:
        self.last = make_product("Door Hook", tier=Product.Tier.LAST)
        self.standard = [make_product(f"Lamp {number}") for number in range(8)]
        self.first = make_product("Heron", tier=Product.Tier.FIRST)

    def test_tier_one_leads_and_tier_three_closes(self) -> None:
        listed = list(list_products())
        self.assertEqual(listed[0], self.first)
        self.assertEqual(listed[-1], self.last)

    def test_a_tier_is_mixed_in_an_order_that_stays_the_same(self) -> None:
        mixed = sorted(
            self.standard,
            key=lambda product: md5(
                str(product.pk).encode(), usedforsecurity=False
            ).hexdigest(),
        )
        self.assertEqual(list(list_products())[1:-1], mixed)
        self.assertNotEqual(mixed, self.standard)
        self.assertNotEqual(mixed, self.standard[::-1])

    def test_newest_is_still_a_sort(self) -> None:
        listed = list(list_products(sort="newest"))
        self.assertEqual(listed, [self.first, *self.standard[::-1], self.last])

    def test_search_orders_equal_matches_by_tier(self) -> None:
        low = make_product("Garden Heron", tier=Product.Tier.LAST)
        high = make_product("Garden Heron", slug="garden-heron-2")
        update_search_vectors(products=Product.objects.all())
        found = search_products(query="garden heron").products
        self.assertEqual(
            list(found.order_by(*SEARCH_SORTS[SEARCH_DEFAULT_SORT])), [high, low]
        )

    def test_moving_products_changes_only_those_in_another_tier(self) -> None:
        products = Product.objects.filter(pk__in=[self.first.pk, self.last.pk])
        with self.assertLogs("catalog.services") as logs:
            count = set_products_tier(products=products, tier=Product.Tier.FIRST)
        self.assertEqual(count, 1)
        self.assertIn(f"moved to tier 1: {self.last.pk}", logs.output[0])
        self.last.refresh_from_db()
        self.assertEqual(self.last.tier, Product.Tier.FIRST)


@page_settings
class ProductAdminListTests(TestCase):
    def setUp(self) -> None:
        self.client.force_login(
            User.objects.create_superuser("staff", "staff@example.com", "x")
        )
        garden = Category.objects.create(name="Garden", slug="garden")
        statues = Category.objects.create(name="Statues", slug="statues", parent=garden)
        self.heron = make_product("Heron", category=statues)
        self.bench = make_product("Bench", category=garden)
        self.clock = make_product("Clock")
        self.garden = garden
        self.url = reverse("admin:catalog_product_changelist")

    def shown(self, **query: str | int) -> set[Product]:
        page = self.client.get(self.url, query)
        self.assertEqual(page.status_code, 200)
        return set(page.context["cl"].result_list)

    def test_a_category_filter_includes_its_subcategories(self) -> None:
        self.assertEqual(self.shown(branch=self.garden.pk), {self.heron, self.bench})
        self.assertEqual(self.shown(branch="none"), {self.clock})
        self.assertEqual(self.shown(branch="x"), set())

    def test_the_tier_action_moves_the_selected_products(self) -> None:
        self.client.post(
            self.url,
            {"action": "move_to_tier_1", "_selected_action": [self.heron.pk]},
        )
        self.assertEqual(self.shown(tier=1), {self.heron})


class FacetTests(TestCase):
    def setUp(self) -> None:
        many = Attribute.InputType.MULTISELECT
        material = Attribute.objects.create(
            name="Material", slug="material", input_type=many
        )
        placement = Attribute.objects.create(
            name="Placement", slug="placement", input_type=many, sortable_order=1
        )
        self.values = {
            slug: AttributeValue.objects.create(
                attribute=attribute, name=slug.title(), slug=slug
            )
            for attribute, slug in (
                (material, "bronze"),
                (material, "glass"),
                (placement, "indoors"),
                (placement, "terrace"),
            )
        }
        self.heron = self.piece("Heron", "bronze", "indoors", "terrace")
        self.vase = self.piece("Vase", "glass", "indoors")

    def piece(self, name: str, *slugs: str) -> Product:
        product = make_product(name)
        for slug in slugs:
            ProductAttributeValue.objects.create(
                product=product, value=self.values[slug]
            )
        return product

    def facets(self, **selected: list[str]) -> dict[str, dict[str, int]]:
        facets = get_product_facets(products=list_products(), selected=selected)
        return {
            facet.key: {option.value: option.count for option in facet.options}
            for facet in facets
        }

    def test_a_piece_with_two_placements_is_found_under_each(self) -> None:
        for slug, found in (
            ("terrace", {self.heron}),
            ("indoors", {self.heron, self.vase}),
        ):
            with self.subTest(placement=slug):
                products = filter_products(
                    products=list_products(), selected={"placement": [slug]}
                )
                self.assertEqual(set(products), found)

    def test_an_option_that_would_show_nothing_is_left_out(self) -> None:
        self.assertEqual(
            self.facets(placement=["terrace"]),
            {"material": {"bronze": 1}, "placement": {"indoors": 2, "terrace": 1}},
        )

    def test_a_selected_option_stays_while_it_shows_nothing(self) -> None:
        facets = self.facets(material=["glass"], placement=["terrace"])
        self.assertEqual(facets["material"], {"bronze": 1, "glass": 0})

    def test_deleting_a_value_takes_it_off_its_products(self) -> None:
        update_search_vectors(products=Product.objects.all())
        with self.assertLogs("catalog.services", "INFO") as logs:
            count = delete_attribute_values(
                values=AttributeValue.objects.filter(slug="bronze")
            )
        self.assertEqual(count, 1)
        self.assertIn("material/bronze", logs.output[-1])
        self.assertEqual(
            set(self.heron.attribute_values.all()),
            {self.values["indoors"], self.values["terrace"]},
        )
        self.heron.refresh_from_db()
        self.assertNotIn("bronz", self.heron.search_words)
        self.assertEqual(self.facets()["material"], {"glass": 1})


class SeedCatalogTests(TestCase):
    def seed(self, *arguments: str) -> str:
        out = StringIO()
        photos = "catalog.management.commands.seed_catalog.SEED_DIR"
        with mock.patch(photos, Path("no-photos")):
            call_command("seed_catalog", *arguments, stdout=out)
        return out.getvalue()

    def old_shape(self) -> None:
        interiors = Category.objects.create(name="Interiors", slug="interiors")
        Category.objects.create(name="Figurines", slug="figurines", parent=interiors)
        Category.objects.create(name="Pop & Colour", slug="pop", description="Loud.")
        placement = Attribute.objects.create(
            name="Placement",
            slug="placement",
            input_type=Attribute.InputType.DROPDOWN,
            is_filterable=False,
        )
        AttributeValue.objects.create(
            attribute=placement, name="Outdoors all year", slug="outdoors-all-year"
        )

    def test_an_empty_catalogue_gets_the_whole_tree_and_lists(self) -> None:
        self.seed()
        themes = Category.objects.filter(parent=None)
        self.assertEqual(
            [theme.slug for theme in themes],
            [
                "bronze",
                "garden",
                "glass",
                "curiosities",
                "figurines",
                "lighting",
                "interiors",
            ],
        )
        self.assertFalse(themes.filter(children=None).exists())
        self.assertEqual(Category.objects.get(slug="table-lamps").noun, "table lamp")
        placement = Attribute.objects.get(slug="placement")
        self.assertEqual(placement.input_type, Attribute.InputType.MULTISELECT)
        self.assertEqual(
            [value.name for value in placement.values.all()],
            ["Indoors", "Sheltered terrace", "Outdoors all year"],
        )

    def test_rows_that_exist_stay_as_they_are(self) -> None:
        self.old_shape()
        self.seed()
        figurines = Category.objects.get(slug="figurines")
        self.assertEqual(
            (figurines.name, figurines.parent.slug), ("Figurines", "interiors")
        )
        self.assertEqual(Category.objects.get(slug="pop").parent, None)
        placement = Attribute.objects.get(slug="placement")
        self.assertEqual(placement.input_type, Attribute.InputType.DROPDOWN)
        self.assertEqual(placement.values.count(), 3)

    def test_update_reshapes_the_rows_that_exist(self) -> None:
        self.old_shape()
        product = make_product("Bulldog", category=Category.objects.get(slug="pop"))
        update_search_vectors(products=Product.objects.all())
        self.seed("--update")
        figurines = Category.objects.get(slug="figurines")
        pop = Category.objects.get(slug="pop")
        self.assertEqual(
            (figurines.name, figurines.parent), ("Figurines & statues", None)
        )
        self.assertEqual(
            (pop.name, pop.parent, pop.description), ("Pop art", figurines, "Loud.")
        )
        placement = Attribute.objects.get(slug="placement")
        self.assertEqual(placement.input_type, Attribute.InputType.MULTISELECT)
        self.assertFalse(placement.is_filterable)
        self.assertEqual(
            [value.slug for value in placement.values.all()][-1], "outdoors-all-year"
        )
        self.assertEqual(list(search_products(query="statues").products), [product])
        self.assertIn("updated: 0", self.seed("--update"))

    def test_a_category_under_another_slug_is_named_and_nothing_is_saved(self) -> None:
        Category.objects.create(name="Bronze", slug="brass")
        with self.assertRaisesMessage(CommandError, "Bronze exists under another slug"):
            self.seed()
        self.assertEqual(Category.objects.count(), 1)

    def test_a_piece_that_lacks_a_required_value_is_listed_and_the_rest_is_saved(
        self,
    ) -> None:
        sku = next(iter(PRODUCTS))
        product = make_product("Heron", is_published=False)
        ProductVariant.objects.create(
            product=product, sku=sku, price=10, weight_grams=100, is_default=True
        )
        finish = Attribute.objects.create(
            name="Finish", slug="finish", input_type=Attribute.InputType.DROPDOWN
        )
        ProductTypeAttribute.objects.create(
            product_type=product.product_type, attribute=finish, is_required=True
        )
        self.assertIn(f"{sku}: ", self.seed())
        self.assertTrue(Category.objects.filter(slug="bronze").exists())
        product.refresh_from_db()
        self.assertFalse(product.is_published)


class AdultProductTests(TestCase):
    def setUp(self) -> None:
        self.garden = Category.objects.create(name="Garden", slug="garden")
        self.statues = Category.objects.create(
            name="Statues", slug="statues", parent=self.garden
        )
        self.listed = make_product("Reclining Heron", category=self.statues)
        self.adult = make_product(
            "Reclining Nude", category=self.statues, is_adult=True
        )
        update_search_vectors(products=Product.objects.all())

    def test_listings_leave_adult_products_out(self) -> None:
        self.assertEqual(list(list_products(category=self.garden)), [self.listed])
        self.assertEqual(
            set(list_products(category=self.garden, with_adult=True)),
            {self.listed, self.adult},
        )
        branches = get_category_branches(category=self.garden)
        self.assertEqual(branches.total, 1)
        self.assertEqual([link.count for link in branches.links], [1])

    def test_a_subcategory_without_listed_pieces_is_offered_only_when_open(
        self,
    ) -> None:
        empty = Category.objects.create(name="Urns", slug="urns", parent=self.garden)
        offered = get_category_branches(category=self.garden).links
        self.assertNotIn(empty, [link.category for link in offered])
        opened = get_category_branches(category=empty).links
        self.assertEqual(
            [
                (link.count, link.is_current)
                for link in opened
                if link.category == empty
            ],
            [(0, True)],
        )

    def test_search_leaves_adult_products_out(self) -> None:
        for query, found, is_close in (
            ("heron", [self.listed], False),
            ("nude", [], True),
            ("reclinng", [self.listed], True),
        ):
            with self.subTest(query=query):
                search = search_products(query=query)
                self.assertEqual(list(search.products), found)
                self.assertEqual(search.is_close, is_close)


class MarkAdultProductsTests(TestCase):
    def setUp(self) -> None:
        self.erotic = make_product(
            "Entwined Couple", original_name="An erotic bronze sculpture"
        )
        self.phallus = make_product(
            "Bottle Openers", description="A pair of cast iron fallus bottle openers"
        )
        self.floral = make_product(
            "Floral Candle Stand",
            original_name="A bronze and porcelain floral candle stand",
        )
        self.bikini = make_product("Woman in Bikini")
        self.heron = make_product("Heron")

    def marked(self) -> set[Product]:
        return set(Product.objects.filter(is_adult=True))

    def test_dry_run_lists_without_marking(self) -> None:
        out = StringIO()
        call_command("mark_adult_products", "woman-in-bikini", "--dry-run", stdout=out)
        self.assertEqual(self.marked(), set())
        self.assertIn("3 products match", out.getvalue())
        self.assertNotIn("floral", out.getvalue())

    def test_marks_matching_products_and_the_given_slugs(self) -> None:
        call_command("mark_adult_products", "woman-in-bikini", stdout=StringIO())
        self.assertEqual(self.marked(), {self.erotic, self.phallus, self.bikini})

    def test_unknown_slug_marks_nothing(self) -> None:
        with self.assertRaisesMessage(CommandError, "no-such-piece"):
            call_command("mark_adult_products", "no-such-piece", stdout=StringIO())
        self.assertEqual(self.marked(), set())


class PhotoDownloadTaskTests(TestCase):
    URL = "https://photos.example/heron.jpg"

    def test_a_product_deleted_before_or_during_the_download_is_no_error(self) -> None:
        product = make_product("Heron")

        def delete(*args: object, **kwargs: object) -> mock.MagicMock:
            Product.objects.all().delete()
            response = mock.MagicMock()
            response.__enter__.return_value.read.return_value = b"photo"
            return response

        with mock.patch("catalog.services.urlopen", side_effect=delete) as request:
            for moment in ("during", "before"):
                with (
                    self.subTest(moment=moment),
                    self.assertLogs("catalog.tasks", "INFO") as logs,
                ):
                    download_product_image_task.call(
                        product_id=product.pk, url=self.URL
                    )
                    self.assertIn(f"product {product.pk} was deleted", logs.output[0])
        request.assert_called_once()

    def test_a_failed_download_names_the_product_and_the_photo(self) -> None:
        product = make_product("Heron")
        with (
            mock.patch("catalog.services.urlopen", side_effect=TimeoutError),
            self.assertRaises(TimeoutError) as caught,
        ):
            download_product_image_task.call(product_id=product.pk, url=self.URL)
        self.assertEqual(
            caught.exception.__notes__, [f"product_id={product.pk} url={self.URL}"]
        )
