from decimal import Decimal
from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.forms import ModelForm
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from common.exceptions import BusinessError
from orders.models import FulfillmentLine
from shipping.models import ShippingMethod
from suppliers.models import (
    StockMovement,
    Supplier,
    SupplierFeed,
    SupplierFeedRun,
    SupplierItem,
    SupplierStock,
)
from suppliers.services import (
    check_item_status,
    retail_price,
    review_items,
    set_stock_quantity,
)

Status = SupplierItem.Status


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


class SupplierItemForm(ModelForm):
    """Supplier item whose status change is checked before anything is saved."""

    def clean_status(self) -> str:
        status = self.cleaned_data["status"]
        if "status" in self.changed_data:
            check_item_status(item=self.instance, status=status)
        return status


class InStockFilter(admin.SimpleListFilter):
    title = "in stock"
    parameter_name = "in_stock"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("yes", "Yes"), ("no", "No")]

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[SupplierItem]
    ) -> QuerySet[SupplierItem]:
        if self.value() == "yes":
            return queryset.filter(quantity__gt=0)
        if self.value() == "no":
            return queryset.filter(quantity=0)
        return queryset


class HasProductFilter(admin.SimpleListFilter):
    title = "product"
    parameter_name = "has_product"

    def lookups(self, request: HttpRequest, model_admin: Any) -> list[tuple[str, str]]:
        return [("yes", "Has a product"), ("no", "No product")]

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[SupplierItem]
    ) -> QuerySet[SupplierItem]:
        if self.value() == "yes":
            return queryset.filter(stock__isnull=False)
        if self.value() == "no":
            return queryset.filter(stock__isnull=True)
        return queryset


@admin.register(SupplierItem)
class SupplierItemAdmin(admin.ModelAdmin):
    form = SupplierItemForm
    list_display = [
        "photo",
        "name",
        "sku",
        "feed",
        "cost_price",
        "shop_price",
        "quantity",
        "size",
        "status",
        "product",
        "is_active",
    ]
    list_display_links = ["name"]
    list_editable = ["status"]
    list_filter = ["status", "feed", "is_active", InStockFilter, HasProductFilter]
    list_select_related = ["feed", "stock__variant__product"]
    list_per_page = 100
    search_fields = ["sku", "name"]
    fields = [
        "photo",
        "status",
        "product",
        "supplier",
        "feed",
        "sku",
        "name",
        "cost_price",
        "shop_price",
        "quantity",
        "size",
        "pieces_per_carton",
        "is_active",
    ]
    readonly_fields = [
        "photo",
        "product",
        "supplier",
        "feed",
        "sku",
        "name",
        "cost_price",
        "shop_price",
        "quantity",
        "size",
        "pieces_per_carton",
        "is_active",
    ]
    actions = ["accept", "reject", "undecide"]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: SupplierItem | None = None
    ) -> bool:
        return False

    def get_changelist_form(self, request: HttpRequest, **kwargs: Any) -> Any:
        return super().get_changelist_form(request, form=SupplierItemForm, **kwargs)

    def save_model(
        self, request, obj: SupplierItem, form: ModelForm, change: bool
    ) -> None:
        if "status" in form.changed_data:
            self._review(request, items=[obj], status=obj.status)

    @admin.display(description="Photo")
    def photo(self, obj: SupplierItem) -> str:
        if not obj.image_urls:
            return ""
        return format_html(
            '<a href="{0}" target="_blank" rel="noreferrer">'
            '<img src="{0}" loading="lazy" referrerpolicy="no-referrer" '
            'style="height: 96px;"></a>',
            obj.image_urls[0],
        )

    @admin.display(description="Shop price")
    def shop_price(self, obj: SupplierItem) -> Decimal | None:
        if obj.feed is None:
            return None
        return retail_price(cost_price=obj.cost_price, feed=obj.feed)

    @admin.display(description="Size")
    def size(self, obj: SupplierItem) -> str:
        sides = [obj.height_mm, obj.width_mm, obj.depth_mm]
        parts = []
        if any(sides):
            centimetres = " x ".join(
                f"{side / 10:g}" if side else "?" for side in sides
            )
            parts.append(f"{centimetres} cm")
        if obj.weight_grams:
            parts.append(f"{obj.weight_grams / 1000:g} kg")
        return ", ".join(parts)

    @admin.display(description="Product")
    def product(self, obj: SupplierItem) -> str:
        if obj.stock is None:
            return ""
        product = obj.stock.variant.product
        return format_html(
            '<a href="{}">{}</a>',
            reverse("admin:catalog_product_change", args=[product.pk]),
            "Published" if product.is_published else "Unpublished",
        )

    @admin.action(
        description="Accept: make products of the selected items",
        permissions=["change"],
    )
    def accept(self, request: HttpRequest, queryset: QuerySet[SupplierItem]) -> None:
        self._review_each(request, queryset=queryset, status=Status.ACCEPTED)

    @admin.action(description="Reject the selected items", permissions=["change"])
    def reject(self, request: HttpRequest, queryset: QuerySet[SupplierItem]) -> None:
        self._review_each(request, queryset=queryset, status=Status.REJECTED)

    @admin.action(
        description="Mark the selected items as undecided", permissions=["change"]
    )
    def undecide(self, request: HttpRequest, queryset: QuerySet[SupplierItem]) -> None:
        self._review_each(request, queryset=queryset, status=Status.UNDECIDED)

    def _review_each(
        self, request, *, queryset: QuerySet[SupplierItem], status: str
    ) -> None:
        """Give the items that may take status that status, and name the others."""
        allowed = []
        for item in queryset.select_related("feed", "stock__variant__product"):
            try:
                check_item_status(item=item, status=status)
            except BusinessError as exc:
                self.message_user(request, " ".join(exc.messages), messages.ERROR)
            else:
                allowed.append(item)
        if self._review(request, items=allowed, status=status) and allowed:
            self.message_user(
                request, f"{len(allowed)} items are now {status}.", messages.SUCCESS
            )

    def _review(self, request, *, items: list[SupplierItem], status: str) -> bool:
        """Review the items; show a refusal as a message and return whether it held."""
        try:
            review_items(items=items, status=status)
        except BusinessError as exc:
            self.message_user(request, " ".join(exc.messages), messages.ERROR)
            return False
        return True
