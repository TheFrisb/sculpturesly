from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.forms import ModelForm
from django.http import HttpRequest

from orders.models import FulfillmentLine
from shipping.models import ShippingMethod
from suppliers.models import (
    StockMovement,
    Supplier,
    SupplierFeed,
    SupplierFeedRun,
    SupplierStock,
)
from suppliers.services import set_stock_quantity


class ShippingMethodInline(admin.TabularInline):
    model = ShippingMethod
    extra = 0
    fields = ["name", "carrier", "max_items_per_package", "max_packages", "is_active"]
    show_change_link = True


class SupplierFeedInline(admin.TabularInline):
    model = SupplierFeed
    extra = 0
    fields = [
        "name",
        "slug",
        "parser",
        "product_type",
        "sku_prefix",
        "price_multiplier",
        "priority",
    ]
    autocomplete_fields = ["product_type"]
    prepopulated_fields = {"slug": ["name"]}
    show_change_link = True


class FulfillmentLineInline(admin.TabularInline):
    model = FulfillmentLine
    extra = 0
    can_delete = False
    fields = ["fulfillment", "order_line", "quantity"]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: SupplierStock | None = None
    ) -> bool:
        return False


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ["name", "code", "email", "country", "priority", "is_active"]
    list_filter = ["is_active", "country"]
    search_fields = ["name", "code", "slug", "email"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [ShippingMethodInline, SupplierFeedInline]


@admin.register(SupplierFeed)
class SupplierFeedAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "supplier",
        "parser",
        "product_type",
        "price_multiplier",
        "priority",
        "last_run",
    ]
    list_filter = ["parser", "supplier"]
    list_select_related = ["supplier", "product_type"]
    search_fields = ["name", "slug", "supplier__name"]
    autocomplete_fields = ["supplier", "product_type"]
    prepopulated_fields = {"slug": ["name"]}

    @admin.display(description="Last run")
    def last_run(self, obj: SupplierFeed) -> str:
        run = obj.runs.first()
        return f"{run.status} {run.created_at:%Y-%m-%d %H:%M}" if run else ""


@admin.register(SupplierFeedRun)
class SupplierFeedRunAdmin(admin.ModelAdmin):
    list_display = [
        "feed",
        "status",
        "source",
        "created_count",
        "updated_count",
        "unchanged_count",
        "skipped_count",
        "deactivated_count",
        "invalid_count",
        "created_at",
        "finished_at",
    ]
    list_filter = ["status", "feed"]
    list_select_related = ["feed"]
    readonly_fields = [
        "feed",
        "status",
        "source",
        "finished_at",
        "created_count",
        "updated_count",
        "unchanged_count",
        "skipped_count",
        "deactivated_count",
        "invalid_count",
        "price_warnings",
        "error",
        "created_at",
        "last_updated_at",
    ]
    date_hierarchy = "created_at"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


class StockMovementInline(admin.TabularInline):
    model = StockMovement
    extra = 0
    can_delete = False
    fields = [
        "created_at",
        "reason",
        "quantity_delta",
        "allocated_delta",
        "reference",
        "created_by",
    ]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: SupplierStock | None = None
    ) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[StockMovement]:
        return super().get_queryset(request).select_related("created_by")


class SupplierStockForm(ModelForm):
    def clean_quantity(self) -> int:
        quantity = self.cleaned_data["quantity"]
        allocated = self.instance.quantity_allocated
        if quantity < allocated:
            raise ValidationError(
                f"{allocated} are reserved for orders; the quantity cannot go lower."
            )
        return quantity


@admin.register(SupplierStock)
class SupplierStockAdmin(admin.ModelAdmin):
    form = SupplierStockForm
    list_display = [
        "variant",
        "supplier",
        "feed",
        "supplier_sku",
        "cost_price",
        "quantity",
        "quantity_allocated",
        "quantity_available",
        "pieces_per_carton",
        "is_active",
    ]
    list_filter = ["is_active", "supplier", "feed"]
    list_select_related = ["variant__product", "supplier", "feed"]
    search_fields = [
        "variant__sku",
        "supplier_sku",
        "variant__product__name",
        "supplier__name",
    ]
    autocomplete_fields = ["variant", "supplier"]
    readonly_fields = [
        "feed",
        "feed_quantity",
        "feed_price",
        "pieces_per_carton",
        "quantity_allocated",
        "quantity_available",
    ]
    inlines = [FulfillmentLineInline, StockMovementInline]

    def save_model(
        self,
        request,
        obj: SupplierStock,
        form: ModelForm,
        change: bool,
    ) -> None:
        quantity = obj.quantity
        obj.quantity = form.initial.get("quantity", 0) if change else 0
        super().save_model(request, obj, form, change)
        if quantity != obj.quantity:
            obj.quantity = set_stock_quantity(
                stock=obj, quantity=quantity, user=request.user
            ).quantity
