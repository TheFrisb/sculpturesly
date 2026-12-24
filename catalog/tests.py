import json
from decimal import Decimal
from functools import partial
from hashlib import md5
from io import StringIO
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock

from django.contrib import admin
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import User
from catalog.exceptions import AttributeValueInUseError, CollectionCycleError
from catalog.management.commands.seed_catalog import PIECES, SEED_DIR, STRUCTURE
from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.selectors import (
    get_exact_names,
    get_product_title,
    get_value_collections,
    list_product_attributes,
    list_products,
)
from catalog.services import (
    check_collection_parent,
    delete_attribute_values,
    make_value_collections,
    set_products_tier,
    update_search_vectors,
)
from catalog.tasks import download_product_image_task
from catalog.templatetags.pieces import compared, exact_centimetres, names
from catalog.testing import (
    add_line,
    give,
    make_collection,
    make_filter,
    make_piece,
    make_product,
)
from common.search import text_query
from common.testing import page_settings, png
from content.models import Hero


def find(word: str) -> set[Product]:
    """Return the products whose search index holds a word."""
    query = text_query(words=[word], is_typing=False)
    return set(Product.objects.filter(search_vector=query))


class AttributeValueAdminTests(TestCase):
    def test_moving_a_value_to_another_attribute_refreshes_search(self) -> None:
        shown = Attribute.objects.create(name="Material", slug="m", is_filterable=True)
        hidden = Attribute.objects.create(name="Finish", slug="f", is_filterable=False)
        CollectionGroup.objects.create(name="By m", slug="m", attribute=shown)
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
                self.assertEqual(find("bronze"), {product} if is_found else set())

    def test_a_value_added_by_hand_gets_a_page_and_no_other_value_does(self) -> None:
        self.client.force_login(
            User.objects.create_superuser("staff", "staff@example.com", "x")
        )
        old = make_filter("Subject", "Birds")["birds"]
        CollectionGroup.objects.create(name="S", slug="s", attribute=old.attribute)
        data = {"name": "Owls", "slug": "owls", "sortable_order": 0}
        added = self.client.post(
            reverse("admin:catalog_attributevalue_add"),
            {**data, "attribute": old.attribute_id},
        )
        self.assertEqual(added.status_code, 302)
        names = Collection.objects.order_by("name").values_list("name", flat=True)
        self.assertEqual(list(names), ["Owls"])
        inline = {"name": "Dogs", "slug": "dogs", "sortable_order": 0}
        saved = self.client.post(
            reverse("admin:catalog_attribute_change", args=[old.attribute_id]),
            {
                "name": "Subject",
                "slug": "subject",
                "input_type": old.attribute.input_type,
                "sortable_order": 0,
                "values-TOTAL_FORMS": 1,
                "values-INITIAL_FORMS": 0,
                **{f"values-0-{name}": value for name, value in inline.items()},
            },
        )
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(list(names.all()), ["Dogs", "Owls"])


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
        self.statues = statues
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

    def test_a_category_picker_offers_active_categories_only(self) -> None:
        old = Category.objects.create(
            name="Statues", slug="garden-statues", is_active=False
        )
        picker = self.client.get(
            reverse("admin:autocomplete"),
            {
                "app_label": "catalog",
                "model_name": "product",
                "field_name": "category",
                "term": "statues",
            },
        )
        self.assertEqual(
            [row["id"] for row in picker.json()["results"]],
            [str(self.statues.pk)],
        )
        page = self.client.get(
            reverse("admin:catalog_category_changelist"), {"q": "statues"}
        )
        self.assertEqual(set(page.context["cl"].result_list), {self.statues, old})


class AttributeValueTests(TestCase):
    def test_deleting_a_value_takes_it_off_its_products(self) -> None:
        values = make_filter("Material", "Glass", "Bronze")
        CollectionGroup.objects.create(
            name="By material", slug="material", attribute=values["glass"].attribute
        )
        heron, vase = make_product("Heron"), make_product("Vase")
        give(values["bronze"], heron)
        give(values["glass"], heron, vase)
        update_search_vectors(products=Product.objects.all())
        self.assertEqual(find("bronze"), {heron})
        with self.assertLogs("catalog.services", "INFO") as logs:
            count = delete_attribute_values(
                values=AttributeValue.objects.filter(slug="bronze")
            )
        self.assertEqual(count, 1)
        self.assertIn("material/bronze", logs.output[-1])
        self.assertEqual(list(heron.attribute_values.all()), [values["glass"]])
        self.assertEqual((find("bronze"), find("glass")), (set(), {heron, vase}))

    def test_a_value_that_a_collection_goes_by_is_not_deleted(self) -> None:
        bronze, brass = make_filter("Material", "Bronze", "Brass").values()
        make_collection("Bronze", [bronze])
        with self.assertRaises(AttributeValueInUseError):
            delete_attribute_values(values=AttributeValue.objects.all())
        self.assertEqual(AttributeValue.objects.count(), 2)
        delete_attribute_values(values=AttributeValue.objects.filter(pk=brass.pk))
        self.assertEqual(list(AttributeValue.objects.all()), [bronze])

    def test_a_new_value_of_a_filter_with_an_index_page_brings_its_collection(
        self,
    ) -> None:
        horses, owls = make_filter("Subject", "Horses", "Owls").values()
        group = CollectionGroup.objects.create(
            name="By subject", slug="subject", attribute=horses.attribute
        )
        make_collection("Horses", [horses], group=group)
        made = make_value_collections(attribute=horses.attribute)
        self.assertEqual([page.name for page in made], ["Owls"])
        self.assertEqual((made[0].group, made[0].is_published), (group, True))
        pages = get_value_collections(values=[horses, owls])
        self.assertEqual(pages[owls.pk], made[0])
        self.assertEqual(make_value_collections(attribute=horses.attribute), [])

    def test_the_page_of_a_value_gets_a_longer_slug_where_its_own_is_taken(
        self,
    ) -> None:
        nautical = make_filter("Style", "Nautical", "Modern")["nautical"]
        make_collection("Nautical")
        CollectionGroup.objects.create(
            name="By style", slug="style", attribute=nautical.attribute
        )
        make = partial(make_value_collections, attribute=nautical.attribute)
        (made,) = make(values=[nautical])
        self.assertEqual((made.slug, made.name), ("style-nautical", "Nautical"))
        self.assertEqual(make(values=[nautical]), [])
        Collection.objects.filter(pk=made.pk).update(is_published=False)
        self.assertEqual([page.name for page in make()], ["Modern"])
        self.assertEqual(get_value_collections(values=[nautical]), {})

    def test_a_circle_that_exists_does_not_hold_the_check_of_another_page(self) -> None:
        first, second, own = (make_collection(name) for name in ("A", "B", "C"))
        Collection.objects.filter(pk=first.pk).update(parent=second)
        Collection.objects.filter(pk=second.pk).update(parent=first)
        parent = Collection.objects.get(pk=first.pk)
        check_collection_parent(collection=own, parent=parent)
        with self.assertRaises(CollectionCycleError):
            check_collection_parent(collection=second, parent=parent)

    def test_the_page_of_a_value_names_nothing_but_values_of_its_filter(self) -> None:
        bronze, brass, copper = make_filter(
            "Material", "Bronze", "Brass", "Copper"
        ).values()
        group = CollectionGroup.objects.create(
            name="By material", slug="material", attribute=bronze.attribute
        )
        cheap = make_collection("Bronze under €200", group=group)
        add_line(cheap, bronze, price_below=200)
        make_collection("Bronze by hand", [bronze])
        both = make_collection("Brass & copper", [brass, copper], group=group)
        self.assertEqual(
            get_value_collections(values=[bronze, brass, copper]),
            {brass.pk: both, copper.pk: both},
        )


class ExactNamesTests(SimpleTestCase):
    def test_a_material_is_not_said_beside_a_more_exact_one(self) -> None:
        for materials, listed, joined, title in (
            (("Cameo glass", "Glass"), ["Cameo glass"], "Cameo glass", "Cameo glass"),
            (("Brass", "Glass"), ["Brass", "Glass"], "Brass and glass", None),
            (("Cast iron", "Iron"), ["Cast iron"], "Cast iron", None),
            (("Glass", "Fibreglass"), ["Glass", "Fibreglass"], None, None),
            (("Cats", "Lions & big cats"), ["Cats", "Lions & big cats"], None, None),
        ):
            values = [AttributeValue(name=name) for name in materials]
            joined = joined or f"{listed[0]} and {listed[1].lower()}"
            with self.subTest(materials=materials):
                self.assertEqual(get_exact_names(values=values), listed)
                self.assertEqual(names(values), joined)
                self.assertEqual(
                    get_product_title(name="Moth", materials=values, path=[]),
                    f"Moth · {title or joined}",
                )


class ProductAttributeOrderTests(TestCase):
    def test_filters_follow_the_product_type_and_then_their_own_order(self) -> None:
        product_type = make_product("Heron").product_type
        for name, order, place in (("Colour", 3, 0), ("Finish", 1, 1), ("Kind", 0, 0)):
            ProductTypeAttribute.objects.create(
                product_type=product_type,
                attribute=Attribute.objects.create(
                    name=name, slug=name.lower(), sortable_order=order
                ),
                sortable_order=place,
            )
        attributes = list_product_attributes(product_type_id=product_type.pk)
        self.assertEqual(
            [attribute.name for attribute in attributes], ["Kind", "Colour", "Finish"]
        )


class SeedFilesTests(SimpleTestCase):
    def setUp(self) -> None:
        self.structure: dict[str, Any] = json.loads(STRUCTURE.read_text("utf-8"))
        self.pieces: dict[str, Any] = json.loads(PIECES.read_text("utf-8"))
        self.themes = self.structure["categories"]
        self.subcategories = {
            row["slug"]: row for theme in self.themes for row in theme["subcategories"]
        }
        self.values = {
            row["slug"]: [value["slug"] for value in row["values"]]
            for row in self.structure["attributes"]
        }

    def test_a_slug_stands_once_and_what_is_retired_is_gone_from_the_lists(
        self,
    ) -> None:
        slugs = [row["slug"] for row in self.themes]
        slugs += [
            row["slug"] for theme in self.themes for row in theme["subcategories"]
        ]
        self.assertEqual(len(slugs), len(set(slugs)))
        retired = self.structure["retired"]
        self.assertTrue(set(slugs).isdisjoint(retired["categories"]))
        for attribute, values in self.values.items():
            with self.subTest(attribute=attribute):
                self.assertEqual(len(values), len(set(values)))
                self.assertTrue(
                    set(values).isdisjoint(retired["values"].get(attribute, []))
                )
        self.assertTrue(set(self.values).isdisjoint(retired["attributes"]))

    def test_every_kind_belongs_to_a_subcategory(self) -> None:
        kinds = next(
            row for row in self.structure["attributes"] if row["slug"] == "kind"
        )
        groups = {value["group"] for value in kinds["values"]}
        names = {row["name"] for row in self.subcategories.values()}
        self.assertEqual(groups - names, {"Sculptures"})
        for theme in self.themes[1:]:
            for row in theme["subcategories"]:
                self.assertIn(row["name"], groups)

    def test_the_values_of_a_group_stand_together(self) -> None:
        for row in self.structure["attributes"]:
            groups = [
                name
                for name, _ in groupby(
                    row["values"], key=lambda value: value.get("group", "")
                )
            ]
            with self.subTest(attribute=row["slug"]):
                self.assertEqual(len(groups), len(set(groups)))

    def test_every_piece_is_filed_under_what_the_lists_offer(self) -> None:
        single = {
            row["slug"]
            for row in self.structure["attributes"]
            if row["input_type"] == Attribute.InputType.DROPDOWN
        }
        for row in self.pieces["pieces"]:
            with self.subTest(sku=row["sku"]):
                self.assertIn(row["category"], self.subcategories)
                self.assertIn("kind", row["values"])
                for attribute, slugs in row["values"].items():
                    self.assertLessEqual(set(slugs), set(self.values[attribute]))
                    if attribute in single:
                        self.assertEqual(len(slugs), 1)

    def test_the_kind_of_a_piece_is_one_of_its_subcategory(self) -> None:
        groups = {
            value["slug"]: value["group"]
            for row in self.structure["attributes"]
            if row["slug"] == "kind"
            for value in row["values"]
        }
        sculptures = {row["slug"] for row in self.themes[0]["subcategories"]}
        for row in self.pieces["pieces"]:
            slug = row["category"]
            group = self.subcategories[slug]["name"]
            if slug in sculptures - {"busts-faces"}:
                group = "Sculptures"
            with self.subTest(sku=row["sku"]):
                self.assertEqual(groups[row["values"]["kind"][0]], group)
        themes = {theme["slug"] for theme in self.themes}
        for lead in self.pieces["leads"]:
            with self.subTest(category=lead["category"]):
                self.assertIn(lead["category"], themes | set(self.subcategories))
                if "photo" in lead:
                    self.assertIn(lead["category"], themes)
                    self.assertTrue((SEED_DIR / lead["photo"]).exists())


@page_settings
class SeedCatalogTests(TestCase):
    def seed(self, *arguments: str, photos: str = "no-photos") -> str:
        out = StringIO()
        folder = "catalog.management.commands.seed_catalog.SEED_DIR"
        with mock.patch(folder, Path(photos)):
            call_command("seed_catalog", *arguments, stdout=out)
        return out.getvalue()

    def old_shape(self) -> None:
        self.interiors = Category.objects.create(name="Interiors", slug="interiors")
        self.mirrors = Category.objects.create(
            name="Wall mirrors",
            slug="mirrors",
            parent=self.interiors,
            heading="Look.",
            description="Old words.",
            sortable_order=9,
        )
        self.motif = Attribute.objects.create(
            name="Motif",
            slug="subject",
            sortable_order=9,
            input_type=Attribute.InputType.DROPDOWN,
            is_filterable=False,
        )
        self.hounds = AttributeValue.objects.create(
            attribute=self.motif, name="Hounds", slug="dogs", sortable_order=9
        )

    def listed_piece(self, sku: str) -> Product:
        product = make_product(
            f"Old Name {sku}", is_published=False, description="Words."
        )
        ProductVariant.objects.create(
            product=product,
            sku=sku,
            price=Decimal(10),
            weight_grams=100,
            is_default=True,
        )
        ProductImage.objects.create(
            product=product, image=ContentFile(png(), name="p.png")
        )
        return product

    def test_an_empty_catalogue_gets_the_whole_tree_and_lists(self) -> None:
        self.seed()
        themes = Category.objects.filter(parent=None)
        self.assertEqual(
            [theme.slug for theme in themes],
            [
                "sculptures",
                "garden",
                "lighting",
                "mirrors-wall-decor",
                "home-accessories",
                "curiosities",
            ],
        )
        structure = json.loads(STRUCTURE.read_text("utf-8"))
        self.assertEqual(
            set(
                Category.objects.exclude(parent=None).values_list(
                    "parent__slug", "slug"
                )
            ),
            {
                (theme["slug"], row["slug"])
                for theme in structure["categories"]
                for row in theme["subcategories"]
            },
        )
        self.assertEqual(
            set(AttributeValue.objects.values_list("attribute__slug", "slug")),
            {
                (row["slug"], value["slug"])
                for row in structure["attributes"]
                for value in row["values"]
            },
        )
        lamps = Category.objects.get(slug="lamps")
        self.assertEqual((lamps.noun, lamps.parent.slug), ("lamp", "lighting"))
        self.assertTrue(lamps.rule)
        self.assertEqual(
            list(Attribute.objects.values_list("slug", "input_type")),
            [
                ("kind", "dropdown"),
                ("subject", "multiselect"),
                ("material", "multiselect"),
                ("colour", "multiselect"),
                ("style", "multiselect"),
                ("outdoors", "dropdown"),
                ("sold-as", "dropdown"),
            ],
        )
        owls = AttributeValue.objects.get(attribute__slug="subject", slug="owls")
        self.assertEqual((owls.name, owls.group), ("Owls", "Birds"))
        self.assertTrue(owls.attribute.rule)
        dancers = AttributeValue.objects.get(attribute__slug="subject", slug="dancers")
        self.assertTrue(dancers.rule)
        outdoors = AttributeValue.objects.filter(attribute__slug="outdoors")
        self.assertEqual(
            list(outdoors.values_list("slug", flat=True)),
            ["all-year", "only-under-a-roof"],
        )

    def test_rows_that_exist_stay_as_they_are(self) -> None:
        self.old_shape()
        self.seed()
        self.mirrors.refresh_from_db()
        self.motif.refresh_from_db()
        self.hounds.refresh_from_db()
        self.assertEqual(
            (self.mirrors.name, self.mirrors.parent, self.mirrors.rule),
            ("Wall mirrors", self.interiors, ""),
        )
        self.assertEqual(
            (self.motif.name, self.motif.input_type),
            ("Motif", Attribute.InputType.DROPDOWN),
        )
        self.assertEqual((self.hounds.name, self.hounds.group), ("Hounds", ""))
        self.assertGreater(self.motif.values.count(), 1)

    def test_update_reshapes_the_rows_that_exist(self) -> None:
        self.old_shape()
        bulldog = make_product("Bulldog")
        ProductAttributeValue.objects.create(product=bulldog, value=self.hounds)
        lamps = AttributeValue.objects.create(
            attribute=Attribute.objects.create(name="Kind", slug="kind"),
            name="Lamps for a table",
            slug="table-lamps",
            rule="By hand.",
        )
        Attribute.objects.filter(pk=self.motif.pk).update(is_filterable=True)
        CollectionGroup.objects.create(name="S", slug="s", attribute=self.motif)
        update_search_vectors(products=Product.objects.all())
        self.seed("--update")
        self.mirrors.refresh_from_db()
        self.assertEqual(
            (self.mirrors.name, self.mirrors.parent.slug, self.mirrors.heading),
            ("Mirrors", "mirrors-wall-decor", "Look."),
        )
        self.assertEqual(self.mirrors.noun, "mirror")
        self.assertNotEqual(self.mirrors.description, "Old words.")
        self.assertTrue(self.mirrors.rule)
        self.motif.refresh_from_db()
        self.assertEqual(
            (self.motif.name, self.motif.input_type),
            ("Subject", Attribute.InputType.MULTISELECT),
        )
        self.assertTrue(self.motif.rule)
        self.hounds.refresh_from_db()
        self.assertEqual((self.hounds.name, self.hounds.group), ("Dogs", "Animals"))
        self.assertTrue(self.hounds.rule)
        rows = (self.mirrors, self.motif, self.hounds)
        self.assertEqual([row.sortable_order for row in rows], [0, 1, 0])
        lamps.refresh_from_db()
        self.assertEqual(
            (lamps.name, lamps.group, lamps.rule), ("Table lamps", "Lamps", "By hand.")
        )
        self.assertEqual(find("dogs"), {bulldog})
        self.assertEqual(self.seed("--update").count("updated: 0"), 2)

    def test_a_category_under_another_slug_is_named_and_nothing_is_saved(self) -> None:
        Category.objects.create(name="Garden", slug="yard")
        with self.assertRaisesMessage(CommandError, "Garden exists under another slug"):
            self.seed()
        self.assertEqual(Category.objects.count(), 1)
        self.assertEqual(Attribute.objects.count(), 0)

    def test_an_unpublished_piece_of_the_list_is_named_filed_and_published(
        self,
    ) -> None:
        row = json.loads(PIECES.read_text("utf-8"))["pieces"][0]
        product = self.listed_piece(row["sku"])
        self.assertIn("Products published: 1.", self.seed())
        product.refresh_from_db()
        self.assertEqual(
            (product.name, product.category, product.is_published),
            (row["name"], Category.objects.get(slug=row["category"]), True),
        )
        self.assertEqual(
            set(product.attribute_values.values_list("attribute__slug", "slug")),
            {(key, slug) for key, slugs in row["values"].items() for slug in slugs},
        )
        Product.objects.update(name="My Name")
        self.assertIn("Products published: 0.", self.seed("--update"))
        product.refresh_from_db()
        self.assertEqual(product.name, "My Name")

    def test_photos_and_the_lead_piece_are_given_once(self) -> None:
        lead, other = json.loads(PIECES.read_text("utf-8"))["leads"][:2]
        piece = self.listed_piece(lead["sku"])
        bust = self.listed_piece(other["sku"])
        with TemporaryDirectory() as folder:
            for name in (f"{lead['category']}.webp", lead["photo"]):
                Path(folder, name).write_bytes(png())
            self.seed(photos=folder)
            theme = Category.objects.get(slug=lead["category"])
            self.assertTrue(theme.image and theme.lead_image)
            self.assertEqual(theme.lead_product, piece)
            busts = Category.objects.get(slug=other["category"])
            self.assertEqual((busts.lead_product, busts.lead_image), (bust, ""))
            theme.image.save("mine.png", ContentFile(png()))
            theme.lead_product = make_piece("Heron")
            theme.save()
            chosen = (theme.image.name, theme.lead_image.name, theme.lead_product)
            self.seed("--update", photos=folder)
        theme.refresh_from_db()
        self.assertEqual(
            (theme.image.name, theme.lead_image.name, theme.lead_product), chosen
        )

    def test_a_piece_that_lacks_a_required_value_is_listed_and_the_rest_is_saved(
        self,
    ) -> None:
        sku = json.loads(PIECES.read_text("utf-8"))["pieces"][0]["sku"]
        product = self.listed_piece(sku)
        finish = Attribute.objects.create(
            name="Finish", slug="finish", input_type=Attribute.InputType.DROPDOWN
        )
        ProductTypeAttribute.objects.create(
            product_type=product.product_type, attribute=finish, is_required=True
        )
        self.assertIn(f"Not published, {sku}: ", self.seed())
        self.assertTrue(Category.objects.filter(slug="sculptures").exists())
        product.refresh_from_db()
        self.assertFalse(product.is_published)

    def test_old_categories_are_switched_off_and_their_pieces_counted(self) -> None:
        self.old_shape()
        vases = Category.objects.create(
            name="Vases", slug="vases-urns-boxes", parent=self.interiors
        )
        attic = Category.objects.create(name="Attic", slug="attic")
        make_product("Urn", category=vases)
        output = self.seed("--update", "--retire-categories")
        self.assertIn("Categories switched off: 2.", output)
        self.assertIn("in a category that is off: 1.", output)
        self.assertEqual(
            set(Category.objects.filter(is_active=False)), {self.interiors, vases}
        )
        attic.refresh_from_db()
        self.assertTrue(attic.is_active)
        self.assertIn("switched off: 0.", self.seed("--retire-categories"))

    def test_what_leads_to_an_old_category_from_the_home_page_is_named(self) -> None:
        self.old_shape()
        slides = (
            ("See the rooms", "/category/interiors/?sort=newest", True),
            ("See the garden", "/category/garden/", True),
            ("Last year", "/category/interiors/", False),
        )
        Hero.objects.bulk_create(
            Hero(title=title, button_label="Go", button_url=url, is_active=is_active)
            for title, url, is_active in slides
        )
        output = self.seed("--update", "--retire-categories")
        for title, is_named in (
            ("the hero See the rooms leads", True),
            ("See the garden", False),
            ("Last year", False),
        ):
            with self.subTest(title=title):
                self.assertEqual(title in output, is_named)

    def test_a_category_that_stays_is_not_switched_off_with_its_parent(self) -> None:
        self.old_shape()
        with self.assertRaisesMessage(CommandError, "that goes: Wall mirrors."):
            self.seed("--retire-categories")
        self.assertEqual(Category.objects.filter(is_active=True).count(), 2)

    def test_old_values_are_deleted_and_values_added_by_hand_stay(self) -> None:
        self.seed()
        subject = Attribute.objects.get(slug="subject")
        placement = Attribute.objects.create(name="Placement", slug="placement")
        abstract, comets, indoors, cellar = (
            AttributeValue.objects.create(
                attribute=attribute, name=slug.title(), slug=slug
            )
            for attribute, slug in (
                (subject, "abstract"),
                (subject, "comets"),
                (placement, "indoors"),
                (placement, "cellar"),
            )
        )
        product = make_product("Bell")
        for value in (abstract, comets, indoors):
            ProductAttributeValue.objects.create(product=product, value=value)
        output = self.seed("--retire-values")
        self.assertIn("Filter values deleted: 2. Filters deleted: none.", output)
        self.assertEqual(list(product.attribute_values.all()), [comets])
        cellar.delete()
        output = self.seed("--retire-values")
        self.assertIn("Filter values deleted: 0. Filters deleted: Placement.", output)
        self.assertFalse(Attribute.objects.filter(slug="placement").exists())

    def test_an_old_value_that_a_collection_goes_by_stops_the_seed(self) -> None:
        self.seed()
        subject = Attribute.objects.get(slug="subject")
        abstract = AttributeValue.objects.create(
            attribute=subject, name="Abstract", slug="abstract"
        )
        make_collection("Abstract", [abstract])
        with self.assertRaisesMessage(CommandError, "while a collection goes by it"):
            self.seed("--retire-values")
        self.assertTrue(AttributeValue.objects.filter(pk=abstract.pk).exists())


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


class SizeTextTests(SimpleTestCase):
    def test_a_size_has_a_decimal_only_when_it_needs_one(self) -> None:
        self.assertEqual(
            [exact_centimetres(size) for size in (207, 400)], ["20.7", "40"]
        )

    def test_the_difference_is_that_of_the_rounded_heights(self) -> None:
        for height, other, text in (
            (240, 400, "16 cm shorter"),
            (750, 400, "35 cm taller"),
            (401, 400, "The same height"),
            (None, 400, ""),
            (400, None, ""),
        ):
            with self.subTest(height=height, other=other):
                found = compared(
                    ProductVariant(height_mm=height), ProductVariant(height_mm=other)
                )
                self.assertEqual(found, text)
