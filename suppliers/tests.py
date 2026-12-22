from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib import admin
from django.core.management import CommandError, call_command
from django.test import RequestFactory, TestCase
from django.utils import timezone

from accounts.models import User
from catalog.models import Product, ProductType, ProductVariant
from catalog.testing import make_product
from newsletter.models import StockAlert
from newsletter.services import send_stock_alert
from suppliers.exceptions import UnreadableFeedError
from suppliers.models import (
    StockMovement,
    Supplier,
    SupplierFeed,
    SupplierFeedRun,
    SupplierItem,
    SupplierStock,
)
from suppliers.services import import_feed, review_items, send_due_stock_alerts


class SupplierStockAdminTests(TestCase):
    def test_new_stock_records_a_movement_only_for_units(self) -> None:
        request = RequestFactory().post("/")
        request.user = User.objects.create_user("staff", "staff@example.com")
        supplier = Supplier.objects.create(name="S", slug="s", code="S", country="NL")
        product = make_product("Heron")
        model_admin = admin.site.get_model_admin(SupplierStock)
        form_class = model_admin.get_form(request)
        for quantity, movements in ((0, []), (3, [3])):
            with self.subTest(quantity=quantity):
                variant = ProductVariant.objects.create(
                    product=product, sku=f"A-{quantity}", price=10, weight_grams=100
                )
                stock = SupplierStock(
                    variant=variant,
                    supplier=supplier,
                    supplier_sku=variant.sku,
                    cost_price=5,
                    quantity=quantity,
                )
                model_admin.save_model(
                    request, stock, form_class(instance=stock), change=False
                )
                stock.refresh_from_db()
                self.assertEqual(stock.quantity, quantity)
                deltas = StockMovement.objects.filter(stock=stock)
                self.assertEqual(
                    list(deltas.values_list("quantity_delta", flat=True)), movements
                )


class StockAlertSweepTests(TestCase):
    def test_an_alert_that_cannot_be_sent_does_not_stop_the_others(self) -> None:
        product = make_product("Heron")
        variant = ProductVariant.objects.create(
            product=product, sku="A-1", price=10, weight_grams=100
        )
        SupplierStock.objects.create(
            variant=variant,
            supplier=Supplier.objects.create(name="S", slug="s", code="S"),
            supplier_sku="A-1",
            cost_price=5,
            quantity=3,
        )
        alerts = [
            StockAlert.objects.create(
                email=f"{name}@example.com",
                variant=variant,
                token=name,
                confirmed_at=timezone.now(),
            )
            for name in ("anna", "ben", "cleo")
        ]

        def send(*, alert: StockAlert) -> bool:
            if alert == alerts[1]:
                raise ValueError("no template")
            return send_stock_alert(alert=alert)

        with (
            patch("suppliers.services.sweeps.send_stock_alert", send),
            self.assertLogs("suppliers.services.sweeps", "ERROR") as logs,
        ):
            self.assertEqual(send_due_stock_alerts(), 2)
        self.assertEqual(list(StockAlert.objects.all()), [alerts[1]])
        self.assertIn(f"Could not send stock alert {alerts[1].pk}", logs.output[0])


class ImportFeedTests(TestCase):
    LOGGER = "suppliers.services.feed_import"

    def setUp(self) -> None:
        self.feed = SupplierFeed.objects.create(
            supplier=Supplier.objects.create(name="S", slug="s", code="S"),
            name="Feed",
            slug="feed",
            parser="baakman",
            product_type=ProductType.objects.create(name="T", slug="t"),
            price_multiplier=Decimal(2),
        )

    def run_import(self, *rows: tuple[str, str, int]) -> SupplierFeedRun:
        with self.captureOnCommitCallbacks(execute=True):
            return import_feed(
                feed=self.feed, source=BytesIO(self.xml(*rows)), force=True
            )

    def xml(self, *rows: tuple[str, str, int]) -> bytes:
        products = "".join(
            f"<product><productcode>{sku}</productcode>"
            f"<description>{name}</description><productprice>{price}</productprice>"
            "<Stock>Limited stock</Stock><Net_weight>1</Net_weight></product>"
            for sku, name, price in rows
        )
        return f"<products>{products}</products>".encode()

    def test_an_unchanged_row_is_not_written_again(self) -> None:
        self.run_import(("A", "Heron", 10))
        review_items(items=SupplierItem.objects.all(), status="accepted")
        saved = SupplierItem.objects.get(), SupplierStock.objects.get()
        run = self.run_import(("A", "Heron", 10))
        self.assertEqual((run.updated_count, run.unchanged_count), (0, 1))
        for row in saved:
            stamp = row.last_updated_at
            row.refresh_from_db()
            self.assertEqual(row.last_updated_at, stamp)

    def test_a_new_price_reaches_the_shop_and_the_log(self) -> None:
        self.run_import(("A", "Heron", 10), ("B", "Owl", 10))
        review_items(items=SupplierItem.objects.all(), status="accepted")
        variant = ProductVariant.objects.get(sku="A")
        with self.assertLogs(self.LOGGER, "INFO") as logs:
            run = self.run_import(("A", "Heron", 12), ("B", "Owl", 10))
        variant.refresh_from_db()
        self.assertEqual(variant.price, 24)
        self.assertIn(
            f"INFO:{self.LOGGER}:Feed run {run.pk} re-priced 1 variant(s): "
            f"{variant.pk}: 20.00 -> 24.00",
            logs.output,
        )

    def test_a_row_too_long_for_its_columns_does_not_stop_the_others(self) -> None:
        rows = ("A" * 65, "Heron", 10), ("B", "Owl" * 100, 10), ("C", "Fox", 10)
        run = self.run_import(*rows)
        self.assertEqual((run.created_count, run.invalid_count), (2, 1))
        self.assertEqual(len(SupplierItem.objects.get(sku="B").name), 255)
        self.assertEqual(self.run_import(*rows).unchanged_count, 2)

    def test_items_missing_from_the_feed_are_named_in_the_log(self) -> None:
        self.run_import(("A", "Heron", 10), ("B", "Owl", 10))
        gone = SupplierItem.objects.get(sku="B")
        with self.assertLogs(self.LOGGER, "INFO") as logs:
            run = self.run_import(("A", "Heron", 10))
        self.assertEqual(run.deactivated_count, 1)
        self.assertIn(
            f"INFO:{self.LOGGER}:Feed run {run.pk} deactivated supplier item(s) "
            f"{gone.pk}",
            logs.output,
        )

    def test_a_file_that_is_not_xml_is_named_as_the_cause(self) -> None:
        broken = self.xml(("A", "Heron", 10))[:-5]
        for content in (b"", b"<html><p>Not found</html>", broken):
            with self.subTest(content=content):
                with (
                    self.assertLogs(self.LOGGER, "WARNING"),
                    self.assertRaises(UnreadableFeedError),
                ):
                    import_feed(feed=self.feed, source=BytesIO(content))
                run = SupplierFeedRun.objects.first()
                assert run is not None
                self.assertEqual(run.status, SupplierFeedRun.Status.FAILED)
                self.assertIn("The feed file is not valid XML", run.error)

    def test_the_command_refuses_a_file_that_is_not_xml(self) -> None:
        with TemporaryDirectory() as folder:
            file = Path(folder) / "feed.xml"
            file.write_text("<html><p>Not found</html>")
            with (
                self.assertLogs(self.LOGGER, "WARNING"),
                self.assertRaisesMessage(CommandError, "is not valid XML"),
            ):
                call_command("import_supplier_feed", "feed", file)

    def test_a_rejection_names_the_product_it_deletes(self) -> None:
        self.run_import(("A", "Heron", 10))
        [item] = review_items(items=SupplierItem.objects.all(), status="accepted")
        product = Product.objects.get()
        with self.assertLogs("suppliers.services.review", "INFO") as logs:
            review_items(items=[item], status="rejected")
        self.assertFalse(Product.objects.exists())
        self.assertEqual(
            logs.records[0].getMessage(),
            f"Supplier item(s) marked rejected: {item.pk}; "
            f"products deleted: {product.pk}",
        )
