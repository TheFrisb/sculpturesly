from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ActionForm
from django.core.exceptions import ValidationError
from django.db.models import Count, Exists, OuterRef, QuerySet
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from catalog.admin import ProductAdmin
from catalog.models import Product
from tagging.models import ProductTag, Tag
from tagging.services import (
    make_collection,
    merge_tags,
    tag_products,
    untag_products,
    use_as_filter_value,
)

NOTES_SHOWN = 30


class NamedActionForm(ActionForm):
    """Action form with a text box that names a tag or a filter value."""

    named = forms.CharField(
        required=False,
        label="Named:",
        widget=forms.TextInput(attrs={"placeholder": "note, or kind: name"}),
    )


class InUseFilter(admin.SimpleListFilter):
    """Filters tags by whether any product carries them."""

    title = "in use"
    parameter_name = "used"

    def lookups(
        self, request: HttpRequest, model_admin: admin.ModelAdmin
    ) -> list[tuple[str, str]]:
        return [("yes", "On a product"), ("no", "On no product")]

    def queryset(self, request: HttpRequest, queryset: QuerySet[Tag]) -> QuerySet[Tag]:
        used = Exists(ProductTag.objects.filter(tag=OuterRef("pk")))
        if self.value() == "yes":
            return queryset.filter(used)
        if self.value() == "no":
            return queryset.filter(~used)
        return queryset


class TagFilter(admin.SimpleListFilter):
    """Filters products by one tag; lists the notes in use and the tag chosen."""

    title = "tag"
    parameter_name = "tag"

    def lookups(
        self, request: HttpRequest, model_admin: admin.ModelAdmin
    ) -> list[tuple[str, str]]:
        notes = (
            Tag.objects.filter(kind=Tag.Kind.NOTE)
            .annotate(uses=Count("product_tags"))
            .filter(uses__gt=0)
            .order_by("-uses", "name")[:NOTES_SHOWN]
        )
        rows = [(str(tag.pk), tag.name) for tag in notes]
        value = self.value()
        if value and value.isdigit() and value not in dict(rows):
            rows += [(str(tag.pk), str(tag)) for tag in Tag.objects.filter(pk=value)]
        return rows

    def has_output(self) -> bool:
        return super().has_output() or self.value() is not None

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[Product]
    ) -> QuerySet[Product]:
        value = self.value()
        if value is None:
            return queryset
        if not value.isdigit():
            return queryset.none()
        return queryset.filter(tags=int(value))


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ["name", "kind", "slug", "product_count", "created_at"]
    list_filter = ["kind", InUseFilter]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    action_form = NamedActionForm
    actions = ["merge", "as_filter_value", "as_collection"]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Tag]:
        queryset = super().get_queryset(request)
        return queryset.annotate(product_count=Count("product_tags"))

    @admin.display(description="Products", ordering="product_count")
    def product_count(self, obj: Tag) -> str:
        return format_html(
            '<a href="{}?tag={}">{}</a>',
            reverse("admin:catalog_product_changelist"),
            obj.pk,
            obj.product_count,
        )

    @admin.action(
        description="Merge into the tag named in the box",
        permissions=["change"],
    )
    def merge(self, request: HttpRequest, queryset: QuerySet[Tag]) -> None:
        kinds = set(queryset.values_list("kind", flat=True))
        kind, name = _named(request, default=kinds.pop() if len(kinds) == 1 else "")
        if not kind or not name:
            self.message_user(
                request,
                "Type the tag to merge into in the box, as kind: name when the "
                "selected tags are of several kinds.",
                messages.ERROR,
            )
            return
        try:
            tag = merge_tags(tags=queryset, kind=kind, name=name)
        except ValidationError as exc:
            self.message_user(request, " ".join(exc.messages), messages.ERROR)
            return
        self.message_user(request, f"Merged into {tag}.", messages.SUCCESS)

    @admin.action(
        description="Use as a filter value (named in the box, or like the tag)",
        permissions=["change"],
    )
    def as_filter_value(self, request: HttpRequest, queryset: QuerySet[Tag]) -> None:
        _, name = _named(request, default="")
        for tag in queryset:
            try:
                count = use_as_filter_value(tag=tag, name=name)
            except ValidationError as exc:
                self.message_user(request, " ".join(exc.messages), messages.ERROR)
                continue
            self.message_user(
                request,
                f"{tag}: {count} products gained the filter value.",
                messages.SUCCESS,
            )

    @admin.action(
        description="Make a collection, or add new products to it",
        permissions=["change"],
    )
    def as_collection(self, request: HttpRequest, queryset: QuerySet[Tag]) -> None:
        for tag in queryset:
            collection = make_collection(tag=tag)
            self.message_user(
                request,
                format_html(
                    '{} is in the collection <a href="{}">{}</a>.',
                    tag,
                    reverse("admin:catalog_collection_change", args=[collection.pk]),
                    collection,
                ),
                messages.SUCCESS,
            )


class ProductTagInline(admin.TabularInline):
    model = ProductTag
    extra = 0
    autocomplete_fields = ["tag"]
    readonly_fields = ["source"]
    verbose_name = "tag"
    verbose_name_plural = "tags, for your own use; never shown in the shop"

    def get_queryset(self, request: HttpRequest) -> QuerySet[ProductTag]:
        return super().get_queryset(request).select_related("tag")


admin.site.unregister(Product)


@admin.register(Product)
class TaggedProductAdmin(ProductAdmin):
    list_filter = [*ProductAdmin.list_filter, TagFilter]
    inlines = [*ProductAdmin.inlines, ProductTagInline]
    action_form = NamedActionForm
    actions = [*ProductAdmin.actions, "add_tag", "remove_tag"]

    @admin.action(
        description="Add the tag named in the box",
        permissions=["change"],
    )
    def add_tag(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        kind, name = _named(request, default=Tag.Kind.NOTE)
        try:
            count = tag_products(products=queryset, kind=kind, name=name)
        except ValidationError as exc:
            self.message_user(request, " ".join(exc.messages), messages.ERROR)
            return
        self.message_user(
            request, f"{count} products tagged {kind}: {name}.", messages.SUCCESS
        )

    @admin.action(
        description="Take off the tag named in the box",
        permissions=["change"],
    )
    def remove_tag(self, request: HttpRequest, queryset: QuerySet[Product]) -> None:
        kind, name = _named(request, default=Tag.Kind.NOTE)
        count = untag_products(products=queryset, kind=kind, name=name)
        self.message_user(
            request, f"{kind}: {name} taken off {count} products.", messages.SUCCESS
        )


def _named(request: HttpRequest, *, default: str) -> tuple[str, str]:
    """Return the kind and name typed in the box beside the action menu.

    "style: art deco" names a style; text without a kind in front gets default.
    """
    text = request.POST.get("named", "")
    kind, colon, name = text.partition(":")
    if colon and kind.strip().lower() in Tag.Kind.values:
        return kind.strip().lower(), name.strip()
    return default, text.strip()
