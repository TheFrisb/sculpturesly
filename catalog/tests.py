from io import StringIO

from django.contrib import admin
from django.core.management import CommandError, call_command
from django.test import RequestFactory, TestCase

from accounts.models import User
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductType,
)
from catalog.selectors import get_category_branches, list_products, search_products
from catalog.services import update_search_vectors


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
