from hashlib import md5
from io import StringIO

from django.contrib import admin
from django.core.management import CommandError, call_command
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import User
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductType,
)
from catalog.selectors import (
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    get_category_branches,
    list_products,
    search_products,
)
from catalog.services import set_products_tier, update_search_vectors
from common.testing import page_settings


def make_product(name: str, **fields: object) -> Product:
    product_type, _ = ProductType.objects.get_or_create(name="T", slug="t")
    values = {"slug": name.lower().replace(" ", "-"), "is_published": True}
    return Product.objects.create(
        name=name, product_type=product_type, **{**values, **fields}
    )


class AttributeValueAdminTests(TestCase):
    def test_moving_a_value_to_another_attribute_refreshes_search(self) -> None:
        shown = Attribute.objects.create(name="Material", slug="m", is_filterable=True)
        hidden = Attribute.objects.create(name="Finish", slug="f", is_filterable=False)
        value = AttributeValue.objects.create(attribute=shown, name="Bronze", slug="b")
        product = Product.objects.create(
            name="Heron",
            slug="heron",
            is_published=True,
            product_type=ProductType.objects.create(name="T", slug="t"),
        )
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
        count = set_products_tier(products=products, tier=Product.Tier.FIRST)
        self.assertEqual(count, 1)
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

    def shown(self, **query: object) -> set[Product]:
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
