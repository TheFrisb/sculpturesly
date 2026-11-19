from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.forms import ModelForm
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest
from django.utils.html import format_html

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionProduct,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductType,
    ProductTypeAttribute,
    ProductVariant,
    VariantAttributeValue,
)
from catalog.services import (
    publish_product,
    unpublish_product,
    update_search_vectors,
)


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "parent", "is_active", "sortable_order"]
    list_filter = ["is_active"]
    search_fields = ["name", "slug"]
    autocomplete_fields = ["parent", "lead_product"]
    prepopulated_fields = {"slug": ["name"]}
    fieldsets = [
        (
            None,
            {"fields": ["name", "slug", "parent", "is_active", "sortable_order"]},
        ),
        (
            "Page",
            {
                "description": "The tile and page header of a top-level category.",
                "fields": ["heading", "description", "image", "alt"],
            },
        ),
        (
            "Lead tile",
            {
                "description": "A featured piece on its own photo, first in the grid "
                "of a top-level category while no filter is set.",
                "fields": ["lead_product", "lead_image", "lead_alt"],
            },
        ),
        (
            "Note",
            {
                "description": "A text band inside the grid of a top-level category "
                "while no filter is set.",
                "fields": ["note_title", "note_text"],
            },
        ),
    ]

    def save_model(self, request, obj: Category, form: ModelForm, change: bool) -> None:
        super().save_model(request, obj, form, change)
        update_search_vectors(products=Product.objects.filter(is_published=True))


class AttributeValueInline(admin.TabularInline):
    model = AttributeValue
    extra = 0
    prepopulated_fields = {"slug": ["name"]}


@admin.register(Attribute)
class AttributeAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "input_type", "is_filterable", "sortable_order"]
    list_filter = ["input_type", "is_filterable"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [AttributeValueInline]

    def save_related(
        self,
        request,
        form: ModelForm,
        formsets: list[BaseInlineFormSet],
        change: bool,
    ) -> None:
        super().save_related(request, form, formsets, change)
        update_search_vectors(products=Product.objects.filter(is_published=True))


@admin.register(AttributeValue)
class AttributeValueAdmin(admin.ModelAdmin):
    list_display = ["name", "attribute", "slug"]
    list_select_related = ["attribute"]
    search_fields = ["name", "slug", "attribute__name"]
    autocomplete_fields = ["attribute"]

    def save_model(
        self, request, obj: AttributeValue, form: ModelForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        update_search_vectors(products=Product.objects.filter(is_published=True))


class ProductTypeAttributeInline(admin.TabularInline):
    model = ProductTypeAttribute
    extra = 0
    autocomplete_fields = ["attribute"]


@admin.register(ProductType)
class ProductTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "is_shipping_required"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [ProductTypeAttributeInline]


class ProductAttributeValueInline(admin.TabularInline):
    model = ProductAttributeValue
    extra = 0
    autocomplete_fields = ["value"]


class ProductVariantInline(admin.TabularInline):
    model = ProductVariant
    extra = 0
    fields = [
        "sku",
        "name",
        "is_default",
        "price",
        "compare_at_price",
        "track_inventory",
        "is_freight_only",
    ]
    show_change_link = True


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 0
    fields = [
        "preview",
        "image",
        "alt",
        "is_styled",
        "variants",
        "sortable_order",
        "source_url",
    ]
    readonly_fields = ["preview", "source_url"]

    def get_formset(
        self, request: HttpRequest, obj: Product | None = None, **kwargs: Any
    ) -> type[BaseInlineFormSet]:
        formset = super().get_formset(request, obj, **kwargs)
        formset.form.base_fields["variants"].queryset = ProductVariant.objects.filter(
            product=obj
        )
        return formset

    @admin.display(description="Preview")
    def preview(self, obj) -> str:
        if not obj.pk or not obj.image:
            return ""
        return format_html('<img src="{}" style="height: 80px;">', obj.thumbnail.url)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "slug",
        "product_type",
        "category",
        "is_published",
        "published_at",
    ]
    list_filter = ["is_published", "has_free_shipping", "product_type", "category"]
    list_select_related = ["product_type", "category"]
    search_fields = ["name", "slug", "variants__sku"]
    autocomplete_fields = ["product_type", "category"]
    prepopulated_fields = {"slug": ["name"]}
    date_hierarchy = "published_at"
    inlines = [ProductAttributeValueInline, ProductVariantInline, ProductImageInline]
    actions = ["publish", "unpublish"]

    def save_related(
        self,
        request,
        form: ModelForm,
        formsets: list[BaseInlineFormSet],
        change: bool,
    ) -> None:
        super().save_related(request, form, formsets, change)
        update_search_vectors(products=Product.objects.filter(pk=form.instance.pk))

    @admin.action(description="Publish selected products")
    def publish(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        for product in queryset:
            try:
                publish_product(product=product)
            except ValidationError as exc:
                self.message_user(
                    request, f"{product}: {' '.join(exc.messages)}", messages.ERROR
                )

    @admin.action(description="Unpublish selected products")
    def unpublish(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        for product in queryset:
            unpublish_product(product=product)


class VariantAttributeValueInline(admin.TabularInline):
    model = VariantAttributeValue
    extra = 0
    autocomplete_fields = ["value"]


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = [
        "sku",
        "name",
        "product",
        "price",
        "is_default",
        "track_inventory",
        "is_freight_only",
    ]
    list_filter = ["is_default", "track_inventory", "is_freight_only"]
    list_select_related = ["product"]
    search_fields = ["sku", "name", "product__name"]
    autocomplete_fields = ["product"]
    inlines = [VariantAttributeValueInline]


class CollectionProductInline(admin.TabularInline):
    model = CollectionProduct
    extra = 0
    autocomplete_fields = ["product"]


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "is_published"]
    list_filter = ["is_published"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [CollectionProductInline]
