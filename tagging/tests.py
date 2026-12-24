from django.db.models import Model
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from catalog.models import (
    Attribute,
    AttributeValue,
    Collection,
    CollectionGroup,
    Product,
    ProductType,
    ProductTypeAttribute,
)
from common.search import text_query
from common.testing import page_settings
from tagging.exceptions import TagHasNoAttributeError, UnusableTagError
from tagging.models import ProductTag, Tag
from tagging.selectors import get_tag_vocabulary
from tagging.services import (
    get_tag,
    make_collection,
    merge_tags,
    replace_product_tags,
    set_product_tags,
    tag_products,
    untag_products,
    use_as_filter_value,
)

MODEL, STAFF = ProductTag.Source.MODEL, ProductTag.Source.STAFF


class TaggingTestCase(TestCase):
    def setUp(self) -> None:
        self.product_type = ProductType.objects.create(name="Sculpture", slug="s")
        self.heron = self.piece("Heron")
        self.horse = self.piece("Horse")
        self.urn = self.piece("Urn")

    def piece(self, name: str, **fields: object) -> Product:
        fields.setdefault("product_type", self.product_type)
        return Product.objects.create(name=name, slug=name.lower(), **fields)

    def tags(self, product: Product) -> set[tuple[str, str, str]]:
        rows = ProductTag.objects.filter(product=product)
        return set(rows.values_list("tag__kind", "tag__name", "source"))


class TagServiceTests(TaggingTestCase):
    def test_a_name_finds_its_tag_whatever_the_case_and_spacing(self) -> None:
        tag = get_tag(kind="style", name="art deco")
        self.assertEqual(get_tag(kind="style", name="  Art   Deco "), tag)
        self.assertNotEqual(get_tag(kind="theme", name="art deco"), tag)
        for kind, name in (("style", " ! "), ("mood", "calm")):
            with self.assertRaises(UnusableTagError):
                get_tag(kind=kind, name=name)

    def test_setting_tags_replaces_only_what_that_source_gave(self) -> None:
        tag_products(products=Product.objects.all(), kind="note", name="window")
        set_product_tags(
            product=self.heron,
            tags=[("subject", "heron"), ("subject", "bird"), ("subject", "Heron")],
            source=MODEL,
        )
        set_product_tags(
            product=self.heron,
            tags=[("subject", "bird"), ("note", "window")],
            source=MODEL,
        )
        self.assertEqual(
            self.tags(self.heron),
            {("subject", "bird", MODEL), ("note", "window", STAFF)},
        )
        set_product_tags(product=self.heron, tags=[], source=MODEL)
        self.assertEqual(self.tags(self.heron), {("note", "window", STAFF)})

    def test_tagging_products_counts_the_new_ones_and_untagging_those_it_had(
        self,
    ) -> None:
        both = Product.objects.filter(pk__in=[self.heron.pk, self.horse.pk])
        self.assertEqual(tag_products(products=both, kind="note", name="Hero"), 2)
        everything = Product.objects.order_by("name")
        self.assertEqual(tag_products(products=everything, kind="note", name="hero"), 1)
        self.assertEqual(Tag.objects.count(), 1)
        self.assertEqual(
            set(Product.objects.filter(tags__kind="note", tags__slug="hero")),
            {self.heron, self.horse, self.urn},
        )
        self.assertEqual(untag_products(products=both, kind="note", name="HERO"), 2)
        self.assertEqual(self.tags(self.urn), {("note", "Hero", STAFF)})
        self.assertEqual(self.tags(self.heron), set())

    def test_merging_moves_the_products_and_deletes_the_other_tags(self) -> None:
        set_product_tags(
            product=self.heron,
            tags=[("subject", "horses"), ("subject", "stallion")],
            source=MODEL,
        )
        set_product_tags(product=self.horse, tags=[("subject", "horse")], source=MODEL)
        tag_products(
            products=Product.objects.filter(pk=self.urn.pk),
            kind="subject",
            name="stallion",
        )
        merged = merge_tags(tags=Tag.objects.all(), kind="subject", name="horse")
        self.assertEqual(list(Tag.objects.all()), [merged])
        self.assertEqual(self.tags(self.heron), {("subject", "horse", MODEL)})
        self.assertEqual(self.tags(self.horse), {("subject", "horse", MODEL)})
        self.assertEqual(self.tags(self.urn), {("subject", "horse", STAFF)})

    def test_a_merge_keeps_a_product_tagged_by_hand_when_the_model_tagged_it_too(
        self,
    ) -> None:
        set_product_tags(product=self.heron, tags=[("subject", "horse")], source=MODEL)
        tag_products(products=Product.objects.all(), kind="subject", name="stallion")
        with self.assertLogs("tagging.services", "INFO") as logs:
            merge_tags(tags=Tag.objects.all(), kind="subject", name="horse")
        self.assertEqual(self.tags(self.heron), {("subject", "horse", STAFF)})
        self.assertIn("stallion", logs.output[-1])

    def test_a_pushed_set_of_tags_replaces_every_tag_of_the_product(self) -> None:
        set_product_tags(product=self.heron, tags=[("colour", "green")], source=MODEL)
        tag_products(products=Product.objects.all(), kind="note", name="window")
        replace_product_tags(
            product=self.heron,
            rows=[
                ("subject", "heron", "heron", MODEL),
                ("note", "window", "Window display", MODEL),
            ],
        )
        self.assertEqual(
            self.tags(self.heron),
            {("subject", "heron", MODEL), ("note", "window", MODEL)},
        )
        self.assertEqual(self.tags(self.urn), {("note", "window", STAFF)})

    def test_a_tag_becomes_a_filter_value_of_the_attribute_named_like_its_kind(
        self,
    ) -> None:
        subject = Attribute.objects.create(
            name="Subject", slug="subject", input_type=Attribute.InputType.MULTISELECT
        )
        ProductTypeAttribute.objects.create(
            product_type=self.product_type, attribute=subject
        )
        birds = AttributeValue.objects.create(
            attribute=subject, name="Birds", slug="birds", sortable_order=4
        )
        CollectionGroup.objects.create(name="S", slug="s", attribute=subject)
        other = self.piece(
            "Poster", product_type=ProductType.objects.create(name="Print", slug="p")
        )
        heron = get_tag(kind="subject", name="heron")
        for product in (self.heron, self.horse, other):
            set_product_tags(product=product, tags=[("subject", "heron")], source=MODEL)
        self.heron.attribute_values.add(birds)

        self.assertEqual(use_as_filter_value(tag=heron, name="Birds"), 1)
        self.assertEqual(list(self.horse.attribute_values.all()), [birds])
        self.assertEqual(other.attribute_values.count(), 0)
        self.assertEqual(use_as_filter_value(tag=heron), 2)
        added = AttributeValue.objects.get(attribute=subject, slug="heron")
        self.assertEqual((added.name, added.sortable_order), ("Heron", 5))
        query = text_query(words=["heron"], is_typing=False)
        found = Product.objects.filter(search_vector=query)
        self.assertIn(self.horse, found)

    def test_a_tag_of_a_kind_without_an_attribute_is_no_filter_value(self) -> None:
        with self.assertRaises(TagHasNoAttributeError):
            use_as_filter_value(tag=get_tag(kind="note", name="window"))

    def test_a_collection_of_a_tag_is_unpublished_and_gains_later_products(
        self,
    ) -> None:
        tag_products(
            products=Product.objects.exclude(pk=self.urn.pk),
            kind="note",
            name="christmas window",
        )
        tag = Tag.objects.get()
        collection = make_collection(tag=tag)
        self.assertEqual(
            (collection.name, collection.slug, collection.is_published),
            ("Christmas window", "christmas-window", False),
        )
        tag_products(products=Product.objects.all(), kind="note", name=tag.name)
        self.assertEqual(make_collection(tag=tag), collection)
        self.assertEqual(Collection.objects.count(), 1)
        self.assertEqual(
            set(collection.products.all()), {self.heron, self.horse, self.urn}
        )

    def test_the_vocabulary_lists_the_most_used_tags_of_each_kind_but_notes(
        self,
    ) -> None:
        for product, names in (
            (self.heron, ["bird", "heron"]),
            (self.horse, ["horse", "bird"]),
            (self.urn, ["bird", "horse", "acanthus"]),
        ):
            set_product_tags(
                product=product,
                tags=[("subject", name) for name in names],
                source=MODEL,
            )
        tag_products(products=Product.objects.all(), kind="note", name="window")
        get_tag(kind="subject", name="unused")
        vocabulary = {row.kind: row.names for row in get_tag_vocabulary(limit=2)}
        self.assertEqual(vocabulary["subject"], ("bird", "horse"))
        self.assertEqual(vocabulary["colour"], ())
        self.assertNotIn("note", vocabulary)


@page_settings
class TagAdminTests(TaggingTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(
            User.objects.create_superuser("staff", "staff@example.com", "x")
        )
        self.products = reverse("admin:catalog_product_changelist")
        self.tag_list = reverse("admin:tagging_tag_changelist")

    def act(self, url: str, action: str, named: str, *rows: Model) -> list[str]:
        page = self.client.post(
            url,
            {
                "action": action,
                "named": named,
                "_selected_action": [row.pk for row in rows],
            },
            follow=True,
        )
        self.assertEqual(page.status_code, 200)
        return [str(message) for message in page.context["messages"]]

    def test_products_are_tagged_and_untagged_from_their_list(self) -> None:
        self.act(self.products, "add_tag", "Window", self.heron, self.horse)
        self.act(self.products, "add_tag", "style: Art Deco", self.heron)
        self.assertEqual(
            self.tags(self.heron),
            {("note", "Window", STAFF), ("style", "Art Deco", STAFF)},
        )
        self.assertEqual(
            self.act(self.products, "add_tag", " ", self.heron),
            ['"note: " cannot be used as a tag.'],
        )
        self.act(self.products, "remove_tag", "window", self.heron)
        self.assertEqual(self.tags(self.heron), {("style", "Art Deco", STAFF)})

    def test_the_product_list_filters_by_a_tag_and_offers_the_notes(self) -> None:
        self.act(self.products, "add_tag", "window", self.heron)
        self.act(self.products, "add_tag", "subject: horse", self.horse)
        note, subject = Tag.objects.order_by("kind")
        page = self.client.get(self.products, {"tag": subject.pk})
        self.assertEqual(list(page.context["cl"].result_list), [self.horse])
        offered = page.context["cl"].filter_specs[-1].lookup_choices
        self.assertEqual(
            offered, [(str(note.pk), "window"), (str(subject.pk), "subject: horse")]
        )
        self.assertContains(self.client.get(self.tag_list), f"?tag={subject.pk}")
        Tag.objects.all().delete()
        page = self.client.get(self.products, {"tag": subject.pk})
        self.assertEqual(list(page.context["cl"].result_list), [])

    def test_a_product_page_lists_its_tags(self) -> None:
        self.act(self.products, "add_tag", "subject: horse", self.horse)
        page = self.client.get(
            reverse("admin:catalog_product_change", args=[self.horse.pk])
        )
        self.assertContains(page, "subject: horse")

    def test_tags_merge_into_the_tag_named_in_the_box(self) -> None:
        self.act(self.products, "add_tag", "subject: horses", self.heron)
        self.act(self.products, "add_tag", "subject: stallion", self.horse)
        self.act(self.products, "add_tag", "theme: riding", self.urn)
        subjects = Tag.objects.filter(kind="subject")
        self.assertEqual(
            self.act(self.tag_list, "merge", "horse", *subjects),
            ["Merged into subject: horse."],
        )
        self.assertEqual(self.tags(self.horse), {("subject", "horse", STAFF)})
        for named in ("", "equestrian"):
            messages = self.act(self.tag_list, "merge", named, *Tag.objects.all())
            self.assertIn("Type the tag to merge into", messages[0])
        self.assertEqual(Tag.objects.count(), 2)

    def test_a_tag_becomes_a_collection_from_the_tag_list(self) -> None:
        self.act(self.products, "add_tag", "window", self.heron)
        messages = self.act(self.tag_list, "as_collection", "", *Tag.objects.all())
        self.assertIn("is in the collection", messages[0])
        self.assertEqual(list(Collection.objects.get().products.all()), [self.heron])

    def test_a_note_cannot_become_a_filter_value(self) -> None:
        self.act(self.products, "add_tag", "window", self.heron)
        messages = self.act(self.tag_list, "as_filter_value", "", *Tag.objects.all())
        self.assertIn("No attribute has the slug note", messages[0])
