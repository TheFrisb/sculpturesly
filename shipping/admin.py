from django.contrib import admin

from shipping.models import ShippingMethod, ShippingRate


class ShippingRateInline(admin.TabularInline):
    model = ShippingRate
    extra = 0


@admin.register(ShippingMethod)
class ShippingMethodAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "supplier",
        "carrier",
        "max_items_per_package",
        "max_packages",
        "is_active",
    ]
    list_filter = ["is_active", "supplier"]
    list_select_related = ["supplier"]
    search_fields = ["name", "carrier", "supplier__name"]
    autocomplete_fields = ["supplier"]
    inlines = [ShippingRateInline]


@admin.register(ShippingRate)
class ShippingRateAdmin(admin.ModelAdmin):
    list_display = [
        "method",
        "country",
        "min_weight_grams",
        "max_weight_grams",
        "cost_price",
        "price",
        "min_delivery_days",
        "max_delivery_days",
    ]
    list_filter = ["method__supplier", "country"]
    list_select_related = ["method__supplier"]
    search_fields = ["country", "method__name", "method__supplier__name"]
    autocomplete_fields = ["method"]
