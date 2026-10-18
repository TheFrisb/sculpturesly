from django.contrib import admin

from cart.models import Cart, CartLine


class CartLineInline(admin.TabularInline):
    model = CartLine
    extra = 0
    autocomplete_fields = ["variant"]


@admin.register(Cart)
class CartAdmin(admin.ModelAdmin):
    list_display = ["token", "user", "email", "last_updated_at"]
    list_select_related = ["user"]
    search_fields = ["token", "email", "user__email"]
    autocomplete_fields = ["user", "shipping_address", "billing_address"]
    readonly_fields = ["token"]
    date_hierarchy = "last_updated_at"
    inlines = [CartLineInline]
