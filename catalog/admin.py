from collections import defaultdict
from collections.abc import Callable
from typing import Any

from django.contrib import admin, messages
from django.contrib.admin import ActionLocation
from django.core.exceptions import ValidationError
from django.db.models import QuerySet, TextField
from django.db.models.fields.related import RelatedField
from django.forms import ModelForm, Textarea
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductType,
    ProductTypeAttribute,
    ProductVariant,
    SlugRedirect,
    VariantAttributeValue,
)
from catalog.selectors import get_category_branch_ids
from catalog.services import (
    check_category_parent,
    check_product_attribute_values,
    check_variant_attribute_values,
    delete_attribute_values,
    make_value_collections,
    move_category,
    publish_product,
    set_default_variant,
    set_product_attribute_values,
    set_products_adult,
    set_products_tier,
    set_variant_attribute_values,
    unpublish_product,
    update_search_vectors,
    update_search_vectors_of,
)
from common.admin import SlugRedirectMixin, count_rows
from common.forms import SlugRedirectForm

NO_CATEGORY = "none"


class CategoryForm(SlugRedirectForm):
    """Category form that rejects a parent that would create a cycle."""

    def clean_parent(self) -> Category | None:
        parent = self.cleaned_data["parent"]
        check_category_parent(category=self.instance, parent=parent)
        return parent


class ProductImageForm(ModelForm):
    """Product photo form that clears the upscale data when the file changes."""

    class Meta:
        help_texts = {
            "is_styled": "Tick for a photo with a background, such as a room or a "
            "detail. Leave off for a piece on plain white.",
            "sortable_order": "The slider shows photos in this order. The first one on "
            "plain white always leads, beside the ruler.",
        }

    def save(self, commit: bool = True) -> ProductImage:
        if "image" in self.changed_data:
            self.instance.original = ""
            self.instance.upscaler = ""
        return super().save(commit)


class ProductAttributeValueFormSet(BaseInlineFormSet):
    """Product attribute values, validated as one set."""

    def clean(self) -> None:
        super().clean()
        if any(self.errors) or self.instance.product_type_id is None:
            return
        check_product_attribute_values(
            product_type_id=self.instance.product_type_id, values=_kept_values(self)
        )


class VariantAttributeValueFormSet(BaseInlineFormSet):
    """Variant attribute values, validated as one set."""

    def clean(self) -> None:
        super().clean()
        if any(self.errors) or self.instance.product_id is None:
            return
        check_variant_attribute_values(variant=self.instance, values=_kept_values(self))


@admin.register(Category)
class CategoryAdmin(SlugRedirectMixin, admin.ModelAdmin):
    form = CategoryForm
    list_display = [
        "name",
        "slug",
        "parent",
        "is_active",
        "is_open",
        "stock_count",
        "sortable_order",
    ]
    list_filter = ["is_active", "is_open"]
    search_fields = ["name", "slug"]
    autocomplete_fields = ["parent", "lead_product", "link_attribute"]
    readonly_fields = ["is_open", "stock_count"]
    prepopulated_fields = {"slug": ["name"]}
    fieldsets = [
        (
            None,
            {"fields": ["name", "slug", "parent", "is_active", "sortable_order"]},
        ),
        (
            "Page",
            {
                "description": "The page header and, for a top-level category, its "
                "tile. A subcategory without a photo shows its parent's.",
                "fields": [
                    "heading",
                    "description",
                    "short_line",
                    "long_text",
                    "image",
                    "alt",
                    "link_attribute",
                ],
            },
        ),
        (
            "Menu",
            {
                "description": "How the menus show the category.",
                "fields": ["menu_line", "all_label", "is_open", "stock_count"],
            },
        ),
        (
            "Banner",
            {
                "description": "A panoramic photo (14:5). No page shows it at present: "
                "a list goes straight to its pieces.",
                "fields": ["banner_image", "banner_alt"],
            },
        ),
        (
            "Search",
            {
                "description": "How search results and the shopping feeds name the "
                "category and its pieces.",
                "fields": ["seo_title", "noun"],
            },
        ),
        (
            "Filing",
            {
                "description": "What the AI goes by when it files a piece "
                "(make describe, make refile). Without a rule it reads the page's "
                "description. seed_catalog --update puts the rules of "
                "catalog/seed/structure.json back.",
                "fields": ["rule"],
            },
        ),
        (
            "Lead piece",
            {
                "description": "The piece that stands for the category. Without a "
                "page photo the menus show this piece, from the next night on. With "
                "its own upright photo (2:3) it also comes first in the grid of a "
                "top-level category while no filter is set.",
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

    def get_search_results(self, request, queryset, search_term):
        """Offer active categories only in the pickers of the forms."""
        queryset, may_have_duplicates = super().get_search_results(
            request, queryset, search_term
        )
        if request.path == reverse("admin:autocomplete"):
            queryset = queryset.filter(is_active=True)
        return queryset, may_have_duplicates

    def save_model(self, request, obj: Category, form: ModelForm, change: bool) -> None:
        super().save_model(request, obj, form, change)
        if change and "parent" in form.changed_data:
            move_category(category=obj, parent=obj.parent)


class AttributeValueInline(admin.TabularInline):
    model = AttributeValue
    extra = 0
    fields = ["name", "slug", "group", "rule", "sortable_order"]
    formfield_overrides = {TextField: {"widget": Textarea({"rows": 2, "cols": 60})}}
    prepopulated_fields = {"slug": ["name"]}

    def get_queryset(self, request: HttpRequest) -> QuerySet[AttributeValue]:
        return super().get_queryset(request).select_related("attribute")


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
        if change and (form.has_changed() or any(f.has_changed() for f in formsets)):
            update_search_vectors_of(attribute=form.instance)
        added = [value for formset in formsets for value in formset.new_objects]
        if added:
            make_value_collections(attribute=form.instance, values=added)


@admin.register(AttributeValue)
class AttributeValueAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "attribute",
        "group",
        "slug",
        "sortable_order",
        "product_count",
    ]
    list_filter = ["attribute"]
    list_select_related = ["attribute"]
    search_fields = ["name", "slug", "attribute__name"]
    autocomplete_fields = ["attribute"]
    actions = ["retire"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[AttributeValue]:
        rows = super().get_queryset(request)
        return rows.annotate(
            product_count=count_rows(model=ProductAttributeValue, name="value")
        )

    @admin.display(description="Products", ordering="product_count")
    def product_count(self, obj: AttributeValue) -> int:
        return obj.product_count

    @admin.action(
        description="Take selected values off their products and delete them",
        permissions=["delete"],
    )
    def retire(self, request: HttpRequest, queryset: QuerySet[AttributeValue]) -> None:
        try:
            count = delete_attribute_values(values=queryset)
        except ValidationError as exc:
            self.message_user(request, " ".join(exc.messages), messages.ERROR)
            return
        self.message_user(request, f"{count} values deleted.", messages.SUCCESS)

    def save_model(
        self, request, obj: AttributeValue, form: ModelForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        if change and {"name", "attribute"} & set(form.changed_data):
            update_search_vectors_of(value=obj)
        if not change or "attribute" in form.changed_data:
            make_value_collections(attribute=obj.attribute, values=[obj])


class ProductTypeAttributeInline(admin.TabularInline):
    model = ProductTypeAttribute
    extra = 0
    autocomplete_fields = ["attribute"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[ProductTypeAttribute]:
        rows = super().get_queryset(request)
        return rows.select_related("product_type", "attribute")


@admin.register(ProductType)
class ProductTypeAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "is_shipping_required"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [ProductTypeAttributeInline]


class ValueInline(admin.TabularInline):
    """Inline that picks an attribute value, whose name says its attribute."""

    def get_field_queryset(
        self, db: str | None, db_field: RelatedField, request: HttpRequest
    ) -> QuerySet[Any] | None:
        rows = super().get_field_queryset(db, db_field, request)
        if db_field.name != "value":
            return rows
        if rows is None:
            rows = AttributeValue.objects.using(db)
        return rows.select_related("attribute")


class ProductAttributeValueInline(ValueInline):
    model = ProductAttributeValue
    formset = ProductAttributeValueFormSet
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
        "weight_grams",
        "is_freight_only",
    ]
    readonly_fields = ["is_default"]
    show_change_link = True


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    form = ProductImageForm
    extra = 0
    fields = [
        "preview",
        "image",
        "alt",
        "is_styled",
        "variants",
        "sortable_order",
        "source_url",
        "upscaler",
    ]
    readonly_fields = ["preview", "source_url", "upscaler"]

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


class CategoryBranchFilter(admin.SimpleListFilter):
    """Filters products by a category together with all its subcategories."""

    title = "category"
    parameter_name = "branch"

    def lookups(
        self, request: HttpRequest, model_admin: admin.ModelAdmin
    ) -> list[tuple[str, str]]:
        children = _category_children()
        rows = [(NO_CATEGORY, "No category")]
        pending = [(category, 0) for category in reversed(children[None])]
        while pending:
            category, depth = pending.pop()
            rows.append((str(category.pk), f"{'— ' * depth}{category.name}"))
            pending.extend(
                (child, depth + 1) for child in reversed(children[category.pk])
            )
        return rows

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[Product]
    ) -> QuerySet[Product]:
        value = self.value()
        if value is None:
            return queryset
        if value == NO_CATEGORY:
            return queryset.filter(category=None)
        if not value.isdigit():
            return queryset.none()
        ids = get_category_branch_ids(category_ids=[int(value)], only_active=False)
        return queryset.filter(category_id__in=ids)


def _tier_action(tier: Product.Tier) -> Callable[..., None]:
    """Return the changelist action that moves the selected products to tier."""

    @admin.action(
        description=f"Move selected products to {tier.label.lower()}",
        permissions=["change"],
    )
    def move(
        modeladmin: admin.ModelAdmin, request: HttpRequest, queryset: QuerySet[Product]
    ) -> None:
        count = set_products_tier(products=queryset, tier=tier)
        modeladmin.message_user(
            request, f"{count} products moved to tier {tier.value}.", messages.SUCCESS
        )

    move.__name__ = f"move_to_tier_{tier.value}"
    return move


@admin.register(Product)
class ProductAdmin(SlugRedirectMixin, admin.ModelAdmin):
    list_display = [
        "photo",
        "name",
        "slug",
        "product_type",
        "category",
        "tier",
        "is_published",
        "is_adult",
        "published_at",
    ]
    list_display_links = ["photo", "name"]
    list_editable = ["tier"]
    list_filter = [
        "is_published",
        "tier",
        "has_free_shipping",
        "is_adult",
        "is_out_of_collections",
        "writer",
        "product_type",
        CategoryBranchFilter,
    ]
    list_select_related = ["product_type", "category"]
    search_fields = ["name", "family", "original_name", "slug", "variants__sku"]
    autocomplete_fields = ["product_type", "category", "replaced_by"]
    readonly_fields = ["original_name", "writer", "is_published", "published_at"]
    prepopulated_fields = {"slug": ["name"]}
    date_hierarchy = "published_at"
    inlines = [ProductAttributeValueInline, ProductVariantInline, ProductImageInline]
    actions = [
        "publish",
        "unpublish",
        "mark_adult",
        "unmark_adult",
        *(_tier_action(tier) for tier in Product.Tier),
    ]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Product]:
        return super().get_queryset(request).prefetch_related("images")

    @admin.display(description="Photo")
    def photo(self, obj: Product) -> str:
        images = obj.images.all()
        if not images:
            return ""
        return format_html(
            '<img src="{}" alt="" loading="lazy" style="height: 64px;">',
            images[0].picture_webp_400.url,
        )

    def save_related(
        self,
        request,
        form: ModelForm,
        formsets: list[BaseInlineFormSet],
        change: bool,
    ) -> None:
        super().save_related(request, form, formsets, change)
        update_search_vectors(products=Product.objects.filter(pk=form.instance.pk))

    def save_formset(
        self,
        request,
        form: ModelForm,
        formset: BaseInlineFormSet,
        change: bool,
    ) -> None:
        if formset.model is not ProductAttributeValue:
            super().save_formset(request, form, formset, change)
            return
        formset.save(commit=False)
        set_product_attribute_values(
            product=form.instance, values=_kept_values(formset)
        )

    @admin.action(description="Publish selected products", permissions=["change"])
    def publish(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        for product in queryset:
            try:
                publish_product(product=product)
            except ValidationError as exc:
                self.message_user(
                    request, f"{product}: {' '.join(exc.messages)}", messages.ERROR
                )

    @admin.action(description="Unpublish selected products", permissions=["change"])
    def unpublish(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        for product in queryset:
            unpublish_product(product=product)

    @admin.action(description="Mark selected products as adult", permissions=["change"])
    def mark_adult(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        count = set_products_adult(products=queryset, is_adult=True)
        self.message_user(
            request,
            f"{count} products marked adult: left out of listings, search and the "
            "Meta and TikTok feeds.",
            messages.SUCCESS,
        )

    @admin.action(
        description="Unmark selected products as adult", permissions=["change"]
    )
    def unmark_adult(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        count = set_products_adult(products=queryset, is_adult=False)
        self.message_user(request, f"{count} products listed again.", messages.SUCCESS)


class VariantAttributeValueInline(ValueInline):
    model = VariantAttributeValue
    formset = VariantAttributeValueFormSet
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
    actions = ["make_default"]

    def get_readonly_fields(
        self, request: HttpRequest, obj: ProductVariant | None = None
    ) -> list[str]:
        if obj is None:
            return ["is_default"]
        return ["is_default", "product"]

    def save_formset(
        self,
        request,
        form: ModelForm,
        formset: BaseInlineFormSet,
        change: bool,
    ) -> None:
        if formset.model is not VariantAttributeValue:
            super().save_formset(request, form, formset, change)
            return
        formset.save(commit=False)
        set_variant_attribute_values(
            variant=form.instance, values=_kept_values(formset)
        )

    @admin.action(
        description="Make this the default variant",
        permissions=["change"],
        location=ActionLocation.CHANGE_FORM,
    )
    def make_default(
        self, request: HttpRequest, queryset: QuerySet[ProductVariant]
    ) -> None:
        for variant in queryset.select_related("product"):
            set_default_variant(variant=variant)
            self.message_user(
                request,
                f"{variant} is now the default variant of {variant.product}.",
                messages.SUCCESS,
            )


@admin.register(SlugRedirect)
class SlugRedirectAdmin(admin.ModelAdmin):
    list_display = [
        "old_slug",
        "product",
        "category",
        "collection",
        "group",
        "created_at",
    ]
    search_fields = [
        "old_slug",
        "product__name",
        "category__name",
        "collection__name",
        "group__name",
    ]
    autocomplete_fields = ["product", "category", "collection", "group"]


def _category_children() -> dict[int | None, list[Category]]:
    """Return every category under its parent's id, None for the top level."""
    children = defaultdict(list)
    for category in Category.objects.all():
        children[category.parent_id].append(category)
    return children


def _kept_values(formset: BaseInlineFormSet) -> list[AttributeValue]:
    """Return the attribute values of the rows not marked for deletion."""
    return [
        form.instance.value
        for form in formset.forms
        if form.instance.value_id is not None and not form.cleaned_data.get("DELETE")
    ]
