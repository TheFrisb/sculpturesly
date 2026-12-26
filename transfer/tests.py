import json
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import call, patch
from uuid import uuid4

from django.apps import apps
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.db import models
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from catalog.models import (
    Category,
    Collection,
    CollectionGroup,
    Product,
    ProductImage,
    ProductType,
    ProductTypeAttribute,
    ProductVariant,
)
from catalog.testing import make_filter
from common.testing import png
from content.models import Hero, Room, SelectedPiece, Spotlight
from discounts.models import Voucher
from orders.models import Order, OrderLine
from reviews.models import Review
from suppliers.models import (
    StockMovement,
    Supplier,
    SupplierFeed,
    SupplierItem,
    SupplierStock,
)
from suppliers.services import adjust_stock, review_items, set_stock_quantity
from tagging.models import ProductTag, Tag
from tagging.services import set_product_tags, tag_products
from transfer.exceptions import (
    InvalidBundleError,
    InvalidPhotoError,
    MissingPhotosError,
)
from transfer.management.commands.dump_content import copy_rows, get_filtered_rows
from transfer.management.commands.finish_content_load import load_reviews, load_rows
from transfer.pull import (
    MOVEMENTS_FILE,
    REVIEWS_FILE,
    RSYNC_PROGRESS,
    VOUCHERS_FILE,
)
from transfer.remote import RemoteError
from transfer.selectors import (
    get_bundle_items,
    get_content_models,
    get_content_tables,
    get_highlight_differences,
    get_highlights_bundle,
    get_item_bundle,
    get_pushable_items,
    get_undecided_again_items,
    iter_changed_items,
)
from transfer.services import (
    APPLIED,
    KEPT,
    apply_highlights,
    apply_item_bundle,
    queue_feed_import,
    settle_pulled_content,
    store_photo,
)

Status = SupplierItem.Status
CUSTOMER = "zelda.quackenbush@example.com"
TOKEN = "t" * 40


class ContentModelsTests(SimpleTestCase):
    def test_listed_models_reference_listed_models_only(self) -> None:
        listed = set(get_content_models())
        for model in listed:
            for field in [*model._meta.fields, *model._meta.many_to_many]:
                if field.remote_field:
                    with self.subTest(model=model.__name__, field=field.name):
                        self.assertIn(field.remote_field.model, listed)

    def test_all_that_the_journal_and_the_home_page_hold_comes_with_a_pull(
        self,
    ) -> None:
        held = apps.get_app_config("content").get_models()
        left_behind = set(held) - set(get_content_models())
        self.assertEqual({model.__name__ for model in left_behind}, {"PairVote"})

    def test_tables_with_customer_or_account_data_are_not_listed(self) -> None:
        for prefix in (
            "accounts_",
            "analytics_",
            "auth_",
            "cart_",
            "discounts_",
            "django_admin",
            "django_session",
            "mailer_",
            "newsletter_",
            "orders_",
            "payments_",
            "reviews_",
            "suppliers_stockmovement",
        ):
            with self.subTest(prefix=prefix):
                self.assertEqual(
                    [name for name in get_content_tables() if name.startswith(prefix)],
                    [],
                )

    def test_links_without_a_model_are_listed(self) -> None:
        self.assertIn("catalog_productimage_variants", get_content_tables())
        self.assertIn("content_post_products", get_content_tables())

    def test_tags_come_with_a_pull(self) -> None:
        self.assertLessEqual(
            {Tag._meta.db_table, ProductTag._meta.db_table}, set(get_content_tables())
        )


class RsyncProgressTests(SimpleTestCase):
    def test_a_finished_file_gives_the_counts(self) -> None:
        line = b"  1,238,099 100%  146.38kB/s    0:00:08 (xfr#5, to-chk=169/396)"
        found = RSYNC_PROGRESS.search(line)
        assert found is not None
        self.assertEqual(found.groups(), (b"146.38kB/s", b"5", b"169", b"396"))

    def test_a_file_under_way_gives_none(self) -> None:
        self.assertIsNone(RSYNC_PROGRESS.search(b"  32,768   2%   31.2MB/s    0:00:40"))


class StoreTestCase(TestCase):
    def setUp(self) -> None:
        self.product_type = ProductType.objects.create(name="Piece", slug="piece")
        self.supplier = Supplier.objects.create(
            name="Supplier", slug="supplier", code="SUP", country="NL"
        )
        self.feed = SupplierFeed.objects.create(
            supplier=self.supplier,
            name="Feed",
            slug="feed",
            parser="baakman",
            product_type=self.product_type,
            price_multiplier=Decimal(2),
        )

    def make_item(self, sku: str, *, status: str = Status.UNDECIDED) -> SupplierItem:
        item = SupplierItem.objects.create(
            supplier=self.supplier,
            feed=self.feed,
            sku=sku,
            name=f"Piece {sku}",
            cost_price=10,
            quantity=5,
            weight_grams=1000,
        )
        return self.decide(item, status=status)

    def decide(self, item: SupplierItem, *, status: str) -> SupplierItem:
        if item.status != status:
            review_items(items=[item], status=status, download_photos=False)
        return get_bundle_items().get(pk=item.pk)

    def make_stock(self, sku: str) -> SupplierStock:
        stock = self.make_item(sku, status=Status.ACCEPTED).stock
        assert stock is not None
        return stock

    def make_order_line(self, product: Product) -> OrderLine:
        order = Order.objects.create(email=CUSTOMER, customer_note="Quackenbush")
        return OrderLine.objects.create(
            order=order,
            variant=ProductVariant.objects.get(product=product),
            product_name=product.name,
            variant_name="Large",
            sku="X",
            quantity=1,
            unit_price=20,
        )


class FilteredRowsTests(StoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.staff = User.objects.create_user("staff", "staff@example.com", "x")
        self.stock = self.make_stock("A-1")
        self.product = self.stock.variant.product
        set_stock_quantity(stock=self.stock, quantity=9, user=self.staff)
        adjust_stock(
            stock=self.stock,
            allocated_delta=2,
            reason=StockMovement.Reason.ALLOCATE,
            reference="order:42",
        )
        Voucher.objects.create(code="SHARED", kind="percent", value=10)
        Voucher.objects.create(code="OWN", kind="percent", value=10, email=CUSTOMER)
        for status in Review.Status.values:
            Review.objects.create(
                product=self.product,
                order_line=self.make_order_line(self.product),
                rating=4,
                title="",
                body=f'A {status} review,\nwith "quotes"',
                author_name="Zelda Quackenbush",
                status=status,
                published_at=timezone.now(),
            )
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.counts = {
            file: copy_rows(query=query, target=self.folder / file)
            for file, (_, query) in get_filtered_rows().items()
        }

    def test_nothing_about_a_person_is_written(self) -> None:
        text = "".join((self.folder / file).read_text() for file in self.counts)
        for word in ("quackenbush", "zelda", "example.com", "order:", "OWN"):
            with self.subTest(word=word):
                self.assertNotIn(word.lower(), text.lower())
        self.assertNotIn("created_by", text)

    def test_stock_movements_come_back_without_orders_and_accounts(self) -> None:
        kept = StockMovement.objects.exclude(reason=StockMovement.Reason.ALLOCATE)
        before = list(kept.order_by("pk").values_list("pk", "quantity_delta", "reason"))
        StockMovement.objects.all().delete()
        count = load_rows(model=StockMovement, source=self.folder / MOVEMENTS_FILE)
        rows = StockMovement.objects.order_by("pk")
        self.assertEqual(count, len(before))
        self.assertEqual(
            list(rows.values_list("pk", "quantity_delta", "reason")), before
        )
        self.assertFalse(rows.filter(created_by__isnull=False).exists())

    def test_only_shared_vouchers_come_back(self) -> None:
        Voucher.objects.all().delete()
        load_rows(model=Voucher, source=self.folder / VOUCHERS_FILE)
        voucher = Voucher.objects.get()
        self.assertEqual((voucher.code, voucher.email), ("SHARED", ""))
        self.assertIsNone(voucher.usage_limit)

    def test_published_reviews_come_back_under_another_name(self) -> None:
        Review.objects.all().delete()
        Order.objects.all().delete()
        self.assertEqual(load_reviews(source=self.folder / REVIEWS_FILE), 1)
        review = Review.objects.select_related("order_line__order").get()
        self.assertEqual(review.product, self.product)
        self.assertEqual(review.body, 'A published review,\nwith "quotes"')
        self.assertEqual(review.order_line.variant_name, "Large")
        self.assertEqual(review.order_line.order.status, Order.Status.CANCELED)
        self.assertNotIn("Quackenbush", review.author_name)

    def test_no_reviews_make_no_order(self) -> None:
        Order.objects.all().delete()
        Review.objects.all().delete()
        empty = self.folder / "empty.csv"
        copy_rows(query=get_filtered_rows()[REVIEWS_FILE][1], target=empty)
        self.assertEqual(load_reviews(source=empty), 0)
        self.assertFalse(Order.objects.exists())


class SettlePulledContentTests(StoreTestCase):
    def hold(self, *, quantity: int, allocated: int, feed: int | None) -> SupplierStock:
        stock = self.make_stock(f"H-{quantity}-{feed}")
        SupplierStock.objects.filter(pk=stock.pk).update(
            quantity=quantity, quantity_allocated=allocated, feed_quantity=feed
        )
        settle_pulled_content(originals={})
        stock.refresh_from_db()
        return stock

    def test_held_stock_is_released_down_to_the_feed(self) -> None:
        stock = self.hold(quantity=5, allocated=3, feed=2)
        self.assertEqual((stock.quantity, stock.quantity_available), (2, 2))

    def test_held_stock_the_feed_covers_is_released_whole(self) -> None:
        stock = self.hold(quantity=5, allocated=3, feed=5)
        self.assertEqual((stock.quantity, stock.quantity_available), (5, 5))

    def test_stock_without_a_feed_keeps_its_quantity(self) -> None:
        stock = self.hold(quantity=4, allocated=1, feed=None)
        self.assertEqual((stock.quantity, stock.quantity_available), (4, 4))

    def test_stock_that_no_order_holds_is_left_alone(self) -> None:
        stock = self.hold(quantity=7, allocated=0, feed=3)
        self.assertEqual(stock.quantity, 7)

    def test_items_count_as_carried_until_they_change(self) -> None:
        accepted = self.make_item("A-1", status=Status.ACCEPTED)
        self.make_item("A-2", status=Status.REJECTED)
        undecided = self.make_item("A-3")
        settle_pulled_content(originals={})
        pushable = get_pushable_items(unwritten=True)
        self.assertEqual(list(iter_changed_items(items=pushable)), [])
        self.assertEqual(
            list(iter_changed_items(items=get_undecided_again_items())), []
        )
        Product.objects.filter(variants__supplier_stocks=accepted.stock).update(
            description="New"
        )
        self.decide(undecided, status=Status.REJECTED)
        changed = [change.item.sku for change in iter_changed_items(items=pushable)]
        self.assertEqual(changed, ["A-1", "A-3"])

    def test_a_decision_taken_back_is_found(self) -> None:
        item = self.make_item("A-1", status=Status.REJECTED)
        settle_pulled_content(originals={})
        self.decide(item, status=Status.UNDECIDED)
        changes = iter_changed_items(items=get_undecided_again_items())
        self.assertEqual([change.item.sku for change in changes], ["A-1"])

    def test_originals_are_given_back_where_none_came(self) -> None:
        product = self.make_stock("A-1").variant.product
        ProductImage.objects.bulk_create(
            [
                ProductImage(product=product, image="a.jpg"),
                ProductImage(product=product, image="b.jpg", original="b-there.jpg"),
                ProductImage(product=product, image="c.jpg"),
            ]
        )
        settle_pulled_content(
            originals={"a.jpg": "a-here.jpg", "b.jpg": "b-here.jpg", "gone.jpg": "x"}
        )
        self.assertEqual(
            list(
                ProductImage.objects.order_by("image").values_list(
                    "original", flat=True
                )
            ),
            ["a-here.jpg", "b-there.jpg", ""],
        )


class ApplyItemBundleTests(StoreTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.item = self.make_item("A-1", status=Status.ACCEPTED)
        settle_pulled_content(originals={})
        self.base = self.current_digest()

    def current_digest(self) -> str:
        items = get_bundle_items().filter(sku="A-1")
        return next(iter(iter_changed_items(items=items, unchanged=True))).digest

    def bundle(self, description: str, *, base: str) -> dict[str, Any]:
        bundle = json.loads(
            json.dumps(get_item_bundle(item=get_bundle_items().get(sku="A-1")))
        )
        bundle["product"]["description"] = description
        return bundle | {"base": base}

    def edit_here(self, description: str) -> None:
        Product.objects.filter(variants__supplier_stocks__item__sku="A-1").update(
            description=description
        )

    def description(self) -> str:
        return Product.objects.get(
            variants__supplier_stocks__item__sku="A-1"
        ).description

    def test_a_copy_that_is_still_the_base_is_replaced(self) -> None:
        self.edit_here("From the admin")
        bundle = self.bundle("From the push", base=self.current_digest())
        applied = apply_item_bundle(bundle=bundle)
        self.assertEqual(applied.result, APPLIED)
        self.assertEqual(self.description(), "From the push")
        self.assertEqual(applied.digest, self.current_digest())

    def test_an_edit_made_here_since_the_pull_is_kept(self) -> None:
        bundle = self.bundle("From the push", base=self.base)
        self.edit_here("From the admin")
        self.assertEqual(apply_item_bundle(bundle=bundle).result, KEPT)
        self.assertEqual(self.description(), "From the admin")

    def test_force_replaces_an_edit_made_here(self) -> None:
        bundle = self.bundle("From the push", base=self.base)
        self.edit_here("From the admin")
        applied = apply_item_bundle(bundle=bundle, force=True)
        self.assertEqual(applied.result, APPLIED)
        self.assertEqual(self.description(), "From the push")

    def test_a_value_that_a_push_makes_gets_its_page(self) -> None:
        birds = make_filter("Subject", "Birds")["birds"]
        ProductTypeAttribute.objects.create(
            product_type=self.product_type, attribute=birds.attribute
        )
        CollectionGroup.objects.create(name="S", slug="s", attribute=birds.attribute)
        bundle = self.bundle("From the push", base=self.base)
        bundle["product"]["values"] = [
            ["subject", "birds", "Birds"],
            ["subject", "donkeys", "Donkeys"],
        ]
        self.assertEqual(apply_item_bundle(bundle=bundle).result, APPLIED)
        page = Collection.objects.get()
        self.assertEqual((page.name, page.is_published), ("Donkeys", True))

    def test_a_second_machine_does_not_replace_the_first_ones_push(self) -> None:
        first = self.bundle("First machine", base=self.base)
        second = self.bundle("Second machine", base=self.base)
        self.assertEqual(apply_item_bundle(bundle=first).result, APPLIED)
        self.assertEqual(apply_item_bundle(bundle=second).result, KEPT)
        self.assertEqual(self.description(), "First machine")

    def test_one_machine_can_push_again_from_the_answer(self) -> None:
        answer = apply_item_bundle(bundle=self.bundle("One", base=self.base))
        again = apply_item_bundle(bundle=self.bundle("Two", base=answer.digest))
        self.assertEqual(again.result, APPLIED)
        self.assertEqual(self.description(), "Two")

    def test_a_push_whose_answer_got_lost_can_be_repeated(self) -> None:
        bundle = self.bundle("One", base=self.base)
        apply_item_bundle(bundle=bundle)
        self.assertEqual(apply_item_bundle(bundle=bundle).result, APPLIED)

    def test_an_item_rejected_here_since_the_pull_stays_rejected(self) -> None:
        bundle = self.bundle("From the push", base=self.base)
        item = get_bundle_items().get(sku="A-1")
        review_items(items=[item], status=Status.REJECTED)
        self.assertEqual(apply_item_bundle(bundle=bundle).result, KEPT)
        item.refresh_from_db()
        self.assertEqual((item.status, item.stock_id), (Status.REJECTED, None))

    def test_a_sender_that_never_pulled_is_held_to_the_last_push(self) -> None:
        applied = apply_item_bundle(bundle=self.bundle("One", base=""))
        self.assertEqual(applied.result, APPLIED)
        self.edit_here("From the admin")
        kept = apply_item_bundle(bundle=self.bundle("Two", base=""))
        self.assertEqual(kept.result, KEPT)

    def test_a_rejection_never_deletes_a_product(self) -> None:
        bundle = {"supplier": "SUP", "sku": "A-1", "status": Status.REJECTED}
        for force in (False, True):
            with self.subTest(force=force):
                applied = apply_item_bundle(
                    bundle=bundle | {"base": self.base}, force=force
                )
                self.assertEqual(applied.result, KEPT)

    def test_the_digest_of_a_bundle_survives_the_wire(self) -> None:
        self.edit_here("Ünïcode “quotes”")
        bundle = self.bundle("Ünïcode “quotes”", base="0" * 64)
        self.assertEqual(apply_item_bundle(bundle=bundle).result, APPLIED)

    def product(self) -> Product:
        return Product.objects.get(variants__supplier_stocks__item__sku="A-1")

    def tags(self) -> list[tuple[str, str, str]]:
        rows = ProductTag.objects.filter(product=self.product())
        return sorted(rows.values_list("tag__kind", "tag__slug", "source"))

    def test_an_untagged_product_keeps_the_digest_it_had(self) -> None:
        bundle = get_item_bundle(item=get_bundle_items().get(sku="A-1"))
        self.assertNotIn("tags", bundle["product"])
        tag_products(products=Product.objects.all(), kind="note", name="Window")
        self.assertNotEqual(self.current_digest(), self.base)
        ProductTag.objects.all().delete()
        self.assertEqual(self.current_digest(), self.base)

    def test_pushed_tags_replace_the_tags_of_the_product(self) -> None:
        set_product_tags(
            product=self.product(), tags=[("colour", "green")], source="model"
        )
        base = self.current_digest()
        bundle = self.bundle("Tagged", base=base)
        bundle["product"]["tags"] = [
            ["note", "window", "Window", "staff"],
            ["subject", "heron", "heron", "model"],
        ]
        applied = apply_item_bundle(bundle=bundle)
        self.assertEqual(applied.result, APPLIED)
        self.assertEqual(
            self.tags(), [("note", "window", "staff"), ("subject", "heron", "model")]
        )
        self.assertEqual(applied.digest, self.current_digest())
        del bundle["product"]["tags"]
        apply_item_bundle(bundle=bundle | {"base": applied.digest})
        self.assertEqual(self.tags(), [])

    def test_a_tag_given_here_since_the_pull_keeps_a_push_out(self) -> None:
        bundle = self.bundle("From the push", base=self.base)
        tag_products(products=Product.objects.all(), kind="note", name="Window")
        self.assertEqual(apply_item_bundle(bundle=bundle).result, KEPT)
        self.assertEqual(self.tags(), [("note", "window", "staff")])

    def test_tags_that_cannot_be_read_are_refused(self) -> None:
        for row in (
            ["mood", "calm", "calm", "model"],
            ["note", "two words", "two words", "staff"],
            ["note", "window", "Window", "customer"],
            ["note", "window", "Window"],
            ["note", "window", "", "staff"],
            "note",
        ):
            with self.subTest(row=row):
                bundle = self.bundle("Tagged", base=self.base)
                bundle["product"]["tags"] = [row]
                with self.assertRaises(InvalidBundleError):
                    apply_item_bundle(bundle=bundle)
        self.assertEqual(self.description(), "")


class HighlightsTestCase(TestCase):
    """Base case with a category, three pieces and a filled home page.

    Photos are small files in a temporary media folder. Rows are made with
    bulk_create, which skips imagekit, so no rendition exists until a test makes one.
    """

    def setUp(self) -> None:
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=folder))
        product_type = ProductType.objects.create(name="Piece", slug="piece")
        self.garden = self.make(
            Category,
            name="Garden",
            slug="garden",
            heading="Garden & *Fountains.*",
            short_line="Can stay outside all year.",
            menu_line="Statues, fountains, seats, planters",
            image=self.photo(Category),
            banner_image=self.photo(Category),
            lead_image=self.photo(Category),
        )
        self.fountain, self.heron, self.diana = (
            Product.objects.create(
                name=name, slug=name.lower(), product_type=product_type
            )
            for name in ("Fountain", "Heron", "Diana")
        )
        for product, sku in (
            (self.fountain, "F-1"),
            (self.heron, "H-1"),
            (self.diana, "D-1"),
        ):
            ProductVariant.objects.create(
                product=product,
                sku=sku,
                price=Decimal(100),
                weight_grams=1000,
                is_default=True,
            )
        Category.objects.filter(pk=self.garden.pk).update(lead_product=self.fountain)
        self.hero("Say *less.*", product=self.diana)
        self.make(
            Spotlight,
            product=self.diana,
            title="The chase is *over.*",
            button_label="Meet Diana",
            image=self.photo(Spotlight),
        )
        self.make(SelectedPiece, product=self.heron, image=self.photo(SelectedPiece))
        self.terrace = self.make(Collection, name="Terrace", slug="terrace")
        self.make(
            Room,
            title="Terrace",
            image=self.photo(Room),
            product=self.fountain,
            pin_left=50,
            pin_top=40,
            category=self.garden,
            collection=self.terrace,
        )

    def make(self, model: type[models.Model], **fields: Any) -> Any:
        return model._default_manager.bulk_create([model(**fields)])[0]

    def photo(self, model: type[models.Model], *, stored: bool = True) -> str:
        meta = model._meta
        name = f"{meta.app_label}/{meta.model_name}/{uuid4().hex}.png"
        if stored:
            default_storage.save(name, ContentFile(png()))
        return name

    def hero(self, title: str, **fields: Any) -> Hero:
        return self.make(
            Hero,
            title=title,
            button_label="Explore",
            button_url="/category/",
            image=self.photo(Hero),
            mobile_image=self.photo(Hero),
            **fields,
        )

    def bundle(self) -> dict[str, Any]:
        return json.loads(json.dumps(get_highlights_bundle()))

    def change_everything(self) -> None:
        Category.objects.update(
            heading="Changed",
            short_line="",
            menu_line="",
            banner_image="",
            lead_product=None,
        )
        Hero.objects.update(text="Changed", product=None)
        Spotlight.objects.update(title="Changed", product=self.heron)
        SelectedPiece.objects.update(product=self.diana, alt="Changed")
        Room.objects.update(text="Changed", category=None, collection=None)
        self.make(
            Room,
            title="Only here",
            image=self.photo(Room),
            product=self.heron,
            pin_left=1,
            pin_top=1,
        )


class HighlightsBundleTests(HighlightsTestCase):
    def test_rows_are_named_by_slug_sku_and_title(self) -> None:
        bundle = self.bundle()
        self.assertEqual(bundle["categories"][0]["slug"], "garden")
        self.assertEqual(bundle["categories"][0]["lead_sku"], "F-1")
        self.assertEqual([row["sku"] for row in bundle["heroes"]], ["D-1"])
        self.assertEqual(bundle["spotlight"]["sku"], "D-1")
        self.assertEqual([row["sku"] for row in bundle["selected"]], ["H-1"])
        self.assertEqual(bundle["rooms"][0]["category"], "garden")
        self.assertEqual(bundle["rooms"][0]["collection"], "terrace")
        self.assertNotRegex(json.dumps(bundle), r'"(id|pk|\w+_id)"')

    def test_differences_name_changed_rows_and_rows_to_remove(self) -> None:
        bundle = self.bundle()
        self.assertEqual(get_highlight_differences(source=bundle, target=bundle), [])
        self.change_everything()
        self.assertEqual(
            get_highlight_differences(source=bundle, target=self.bundle()),
            [
                (
                    "category garden: "
                    "heading, short_line, menu_line, banner_image, lead_sku"
                ),
                "hero Say *less.*: text, sku",
                "piece in focus: sku, title",
                "selected piece H-1: not on the other side",
                "selected piece D-1: only on the other side, to be removed",
                "room Terrace: text, category, collection",
                "room Only here: only on the other side, to be removed",
            ],
        )

    def test_only_active_heroes_are_sent(self) -> None:
        self.hero("Stand *still.*", sortable_order=2)
        self.hero("Asleep", is_active=False)
        self.assertEqual(
            [(row["title"], row["sortable_order"]) for row in self.bundle()["heroes"]],
            [("Say *less.*", 0), ("Stand *still.*", 2)],
        )

    def test_hero_only_on_the_other_side_is_named_unless_none_is_sent(self) -> None:
        bundle = self.bundle()
        self.hero("Only here")
        self.assertEqual(
            get_highlight_differences(source=bundle, target=self.bundle()),
            ["hero Only here: only on the other side, to be switched off"],
        )
        self.assertEqual(
            get_highlight_differences(
                source=bundle | {"heroes": []}, target=self.bundle()
            ),
            [],
        )


class ApplyHighlightsTests(HighlightsTestCase):
    def test_changed_rows_read_as_the_bundle_again(self) -> None:
        bundle = self.bundle()
        self.change_everything()
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(self.bundle(), bundle)
        self.assertEqual(planned.notes, [])
        self.assertEqual(len(planned.differences), 7)
        garden = Category.objects.get(slug="garden")
        self.assertTrue(default_storage.exists(garden.banner_picture_webp_800.name))

    def test_a_missing_home_page_is_created(self) -> None:
        bundle = self.bundle()
        for model in (Hero, Spotlight, SelectedPiece, Room):
            model._default_manager.all().delete()
        apply_highlights(bundle=bundle)
        self.assertEqual(self.bundle(), bundle)

    def test_bundle_without_heroes_leaves_the_heroes_alone(self) -> None:
        bundle = self.bundle() | {"heroes": [], "spotlight": None}
        Hero.objects.update(title="Kept")
        Spotlight.objects.update(title="Kept")
        self.hero("Also kept", sortable_order=1)
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(planned.differences, [])
        self.assertEqual(
            list(Hero.objects.filter(is_active=True).values_list("title", flat=True)),
            ["Kept", "Also kept"],
        )
        self.assertEqual(Spotlight.objects.get().title, "Kept")

    def test_heroes_come_over_in_their_order(self) -> None:
        Hero.objects.update(sortable_order=1)
        self.hero("Stand *still.*", product=self.heron)
        bundle = self.bundle()
        Hero.objects.filter(title="Stand *still.*").delete()
        Hero.objects.update(sortable_order=0, text="Changed")
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(
            planned.differences,
            [
                "hero Say *less.*: text, sortable_order",
                "hero Stand *still.*: not on the other side",
            ],
        )
        self.assertEqual(self.bundle(), bundle)
        self.assertEqual(
            [(hero.title, hero.product) for hero in Hero.objects.all()],
            [("Stand *still.*", self.heron), ("Say *less.*", self.diana)],
        )

    def test_hero_only_here_is_switched_off_and_kept(self) -> None:
        bundle = self.bundle()
        only_here = self.hero("Only here")
        apply_highlights(bundle=bundle)
        self.assertEqual(self.bundle(), bundle)
        only_here.refresh_from_db()
        self.assertFalse(only_here.is_active)
        self.assertEqual(Hero.objects.count(), 2)

    def test_hero_switched_off_here_is_switched_on_again(self) -> None:
        bundle = self.bundle()
        Hero.objects.update(is_active=False)
        apply_highlights(bundle=bundle)
        self.assertEqual(self.bundle(), bundle)
        self.assertTrue(Hero.objects.get().is_active)

    def test_hero_keeps_showing_without_a_piece_this_side_lacks(self) -> None:
        bundle = self.bundle()
        bundle["heroes"][0]["sku"] = "GONE-1"
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(
            planned.notes,
            ["hero Say *less.*: piece GONE-1 is missing on the receiving side"],
        )
        hero = Hero.objects.get()
        self.assertTrue(hero.is_active)
        self.assertIsNone(hero.product)

    def test_a_room_keeps_showing_without_the_pages_this_side_lacks(self) -> None:
        bundle = self.bundle()
        self.terrace.delete()
        bundle["rooms"][0] |= {"category": "gone", "text": "Applied"}
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(
            planned.notes,
            [
                "room Terrace: category gone is missing on the receiving side",
                "room Terrace: collection terrace is missing on the receiving side",
            ],
        )
        room = Room.objects.get()
        self.assertEqual(
            (room.text, room.category, room.collection), ("Applied", None, None)
        )

    def test_unknown_category_and_pieces_are_left_out_and_noted(self) -> None:
        bundle = self.bundle()
        bundle["categories"].append(bundle["categories"][0] | {"slug": "lighting"})
        bundle["categories"][0]["lead_sku"] = "GONE-1"
        bundle["selected"].append(bundle["selected"][0] | {"sku": "GONE-2"})
        bundle["rooms"][0] |= {"sku": "GONE-3", "text": "Not applied"}
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(
            planned.notes,
            [
                "category garden: piece GONE-1 is missing on the receiving side",
                "category lighting is missing on the receiving side",
                "selected piece: piece GONE-2 is missing on the receiving side",
                "room Terrace: piece GONE-3 is missing on the receiving side",
            ],
        )
        self.assertIsNone(Category.objects.get(slug="garden").lead_product)
        self.assertEqual(SelectedPiece.objects.get().product, self.heron)
        self.assertEqual(Room.objects.get().text, "")
        self.assertEqual(
            get_highlight_differences(source=planned.bundle, target=self.bundle()), []
        )

    def test_piece_is_matched_by_any_of_its_skus(self) -> None:
        ProductVariant.objects.create(
            product=self.heron, sku="H-2", price=Decimal(90), weight_grams=1000
        )
        bundle = self.bundle()
        bundle["selected"][0]["sku"] = "H-2"
        planned = apply_highlights(bundle=bundle)
        self.assertEqual(planned.differences, [])
        self.assertEqual(planned.bundle["selected"][0]["sku"], "H-1")

    def test_photo_not_in_storage_is_named_and_nothing_is_written(self) -> None:
        bundle = self.bundle()
        name = self.photo(Category, stored=False)
        bundle["categories"][0] |= {"banner_mobile_image": name, "heading": "New"}
        with self.assertRaises(MissingPhotosError) as raised:
            apply_highlights(bundle=bundle)
        self.assertEqual(raised.exception.names, [name])
        self.assertEqual(self.garden.heading, Category.objects.get().heading)

    def test_malformed_bundles_are_refused(self) -> None:
        elsewhere = self.photo(ProductImage)
        cases = {
            "photo of another folder": lambda bundle: bundle["categories"][0].update(
                image=elsewhere
            ),
            "unknown field": lambda bundle: bundle["heroes"][0].update(is_active=False),
            "one hero instead of a list": lambda bundle: bundle.update(
                heroes=bundle["heroes"][0]
            ),
            "the hero of an older version": lambda bundle: bundle.update(
                hero=bundle.pop("heroes")[0]
            ),
            "two heroes with one title": lambda bundle: bundle["heroes"].append(
                bundle["heroes"][0]
            ),
            "missing section": lambda bundle: bundle.pop("rooms"),
            "pin out of range": lambda bundle: bundle["rooms"][0].update(pin_left=101),
            "two rooms with one title": lambda bundle: bundle["rooms"].append(
                bundle["rooms"][0]
            ),
            "selected piece without sku": lambda bundle: bundle["selected"][0].update(
                sku=None
            ),
        }
        for label, damage in cases.items():
            bundle = self.bundle()
            damage(bundle)
            with self.subTest(label), self.assertRaises(InvalidBundleError):
                apply_highlights(bundle=bundle)


@override_settings(TRANSFER_TOKEN=TOKEN)
class HighlightsViewTests(HighlightsTestCase):
    def call(self, method: str, *, token: str = TOKEN, **extra: Any) -> Any:
        return getattr(self.client, method)(
            reverse("transfer:highlights"),
            secure=True,
            headers={"Authorization": f"Bearer {token}"},
            **extra,
        )

    def post(self, bundle: Any) -> Any:
        return self.call("post", data=bundle, content_type="application/json")

    def test_get_returns_the_bundle_to_the_token_only(self) -> None:
        self.assertEqual(self.call("get").json(), self.bundle())
        self.assertEqual(self.call("get", token="wrong").status_code, 401)

    def test_matching_bundle_queues_nothing(self) -> None:
        with patch("transfer.tasks.apply_highlights_task") as task:
            answer = self.post(self.bundle())
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(
            answer.json(), {"queued": False, "notes": [], "planned": self.bundle()}
        )
        task.enqueue.assert_not_called()

    def test_changed_bundle_is_queued_and_applies(self) -> None:
        bundle = self.bundle()
        self.change_everything()
        with patch("transfer.tasks.apply_highlights_task") as task:
            answer = self.post(bundle)
        self.assertEqual(answer.status_code, 202)
        self.assertEqual(answer.json()["planned"], bundle)
        task.enqueue.assert_called_once_with(bundle=bundle)
        self.assertNotEqual(self.bundle(), bundle)
        apply_highlights(**task.enqueue.call_args.kwargs)
        self.assertEqual(self.bundle(), bundle)

    def test_photos_to_send_first_are_named(self) -> None:
        bundle = self.bundle()
        name = self.photo(Spotlight, stored=False)
        bundle["spotlight"]["wide_image"] = name
        with patch("transfer.tasks.apply_highlights_task") as task:
            answer = self.post(bundle)
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json(), {"error": "missing_photos", "missing": [name]})
        task.enqueue.assert_not_called()

    def test_unreadable_bundle_is_refused(self) -> None:
        answer = self.post({"categories": []})
        self.assertEqual(answer.status_code, 422)
        self.assertEqual(answer.json()["error"], "invalid_bundle")


class StorePhotoTests(HighlightsTestCase):
    def test_photo_of_a_highlighted_row_is_stored_once(self) -> None:
        name = self.photo(Category, stored=False)
        self.assertTrue(store_photo(name=name, content=png()))
        self.assertFalse(store_photo(name=name, content=png()))
        self.assertTrue(default_storage.exists(name))

    def test_names_outside_the_pushed_folders_are_refused(self) -> None:
        for name in (
            f"accounts/user/{uuid4().hex}.png",
            f"catalog/category/../{uuid4().hex}.png",
            "catalog/category/tile.png",
        ):
            with self.subTest(name), self.assertRaises(InvalidPhotoError):
                store_photo(name=name, content=png())

    def test_only_the_hero_takes_a_photo_wider_than_2048(self) -> None:
        wide = png(size=(2100, 4))
        self.assertTrue(store_photo(name=self.photo(Hero, stored=False), content=wide))
        with self.assertRaises(InvalidPhotoError):
            store_photo(name=self.photo(Category, stored=False), content=wide)


class PushHighlightsCommandTests(HighlightsTestCase):
    def run_command(self, *args: str, remote: dict[str, Any]) -> tuple[str, Any]:
        out = StringIO()
        command = "transfer.management.commands.push_highlights"
        with (
            patch(f"{command}.fetch_highlights", return_value=remote),
            patch(f"{command}.push_highlights") as push,
        ):
            push.return_value = {"queued": False, "notes": ["a note"], "planned": {}}
            call_command("push_highlights", *args, stdout=out)
        return out.getvalue(), push

    def test_matching_remote_sends_nothing(self) -> None:
        output, push = self.run_command(remote=self.bundle())
        self.assertIn("already matches", output)
        push.assert_not_called()

    def test_dry_run_lists_the_rows_and_sends_nothing(self) -> None:
        remote = self.bundle()
        remote["categories"][0]["heading"] = "Older"
        output, push = self.run_command("--dry-run", remote=remote)
        self.assertIn("category garden: heading", output)
        self.assertIn("1 rows differ; nothing was sent.", output)
        push.assert_not_called()

    def test_push_sends_the_local_bundle_and_prints_what_was_left_out(self) -> None:
        remote = self.bundle()
        remote["rooms"] = []
        output, push = self.run_command(remote=remote)
        push.assert_called_once_with(bundle=get_highlights_bundle())
        self.assertIn("room Terrace: not on the other side", output)
        self.assertIn("left out: a note", output)

    def test_remote_of_an_older_version_is_named_and_nothing_is_sent(self) -> None:
        remote = self.bundle()
        remote["hero"] = remote.pop("heroes")[0]
        with self.assertRaisesMessage(CommandError, "Deploy this version there"):
            self.run_command(remote=remote)
        remote = self.bundle()
        for row in remote["categories"]:
            del row["menu_line"]
        with self.assertRaisesMessage(CommandError, "categories.menu_line. Deploy"):
            self.run_command("--dry-run", remote=remote)

    def test_a_failed_request_while_waiting_is_tried_again(self) -> None:
        remote = self.bundle()
        remote["rooms"] = []
        down = RemoteError(status=502, code="http_error", message="502 Bad Gateway")
        command = "transfer.management.commands.push_highlights"
        out = StringIO()
        for answers, expected in (
            ([remote, down, self.bundle()], None),
            ([remote, down, down], "The other side refused: 502 Bad Gateway"),
        ):
            with (
                self.subTest(expected=expected),
                patch(f"{command}.fetch_highlights", side_effect=answers),
                patch(f"{command}.push_highlights") as push,
                patch(f"{command}.time") as clock,
            ):
                clock.monotonic.side_effect = [0, 1, 901]
                push.return_value = {"queued": True, "planned": self.bundle()}
                if expected is None:
                    call_command("push_highlights", stdout=out)
                    self.assertIn("the other side now matches", out.getvalue())
                else:
                    with self.assertRaisesMessage(CommandError, expected):
                        call_command("push_highlights", stdout=out)


class QueueFeedImportTests(StoreTestCase):
    def test_a_file_that_cannot_be_queued_is_not_left_behind(self) -> None:
        with (
            TemporaryDirectory() as folder,
            override_settings(TRANSFER_FEED_ROOT=folder),
            patch("transfer.services.import_supplier_feed_task") as task,
        ):
            queue_feed_import(feed=self.feed, content=b"<products/>")
            self.assertEqual(len(list(Path(folder).iterdir())), 1)
            task.enqueue.side_effect = ConnectionError
            with self.assertRaises(ConnectionError):
                queue_feed_import(feed=self.feed, content=b"<products/>")
            self.assertEqual(len(list(Path(folder).iterdir())), 1)


@override_settings(DEBUG=True)
class PullContentCommandTests(SimpleTestCase):
    def test_a_stop_tells_which_database_is_in_use(self) -> None:
        command = "transfer.management.commands.pull_content"
        for interrupted, message in (
            ("pull.swap_back", "the local database is as it was"),
            ("logger.info", "the other database is in use now"),
        ):
            with (
                self.subTest(interrupted=interrupted),
                patch(
                    f"{command}.LOCAL_HOSTS", {settings.DATABASES["default"]["HOST"]}
                ),
                patch(f"{command}.pull"),
                patch(f"{command}.close_connections"),
                patch(f"{command}.Command._check_tasks"),
                patch(f"{command}.{interrupted}", side_effect=KeyboardInterrupt),
                self.assertRaisesMessage(CommandError, message),
            ):
                call_command("pull_content", "--undo")

    def test_a_stop_while_the_spare_is_dropped_comes_after_the_swap(self) -> None:
        command = "transfer.management.commands.pull_content"
        with (
            patch(f"{command}.LOCAL_HOSTS", {settings.DATABASES["default"]["HOST"]}),
            patch(f"{command}.pull", ORIGINALS_FILE="originals.json") as pull,
            patch(f"{command}.Steps"),
            patch(f"{command}.close_connections"),
            patch(f"{command}.get_originals", return_value={}),
            patch(f"{command}.read_manifest"),
            patch(f"{command}.Command._check"),
            patch(f"{command}.Command._restore"),
        ):
            pull.drop_database.side_effect = [KeyboardInterrupt, None]
            with self.assertRaisesMessage(CommandError, "is in use now"):
                call_command("pull_content", "--file", "content.tar")
            pull.drop_database.assert_has_calls([call(pull.SPARE), call(pull.INCOMING)])
