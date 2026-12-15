from django.contrib import admin
from django.test import RequestFactory, TestCase

from accounts.models import User
from catalog.models import Product, ProductType, ProductVariant
from suppliers.models import StockMovement, Supplier, SupplierStock


class SupplierStockAdminTests(TestCase):
    def test_new_stock_records_a_movement_only_for_units(self) -> None:
        request = RequestFactory().post("/")
        request.user = User.objects.create_user("staff", "staff@example.com")
        supplier = Supplier.objects.create(name="S", slug="s", code="S", country="NL")
        product = Product.objects.create(
            name="Heron",
            slug="heron",
            product_type=ProductType.objects.create(name="T", slug="t"),
        )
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
