from django.contrib import admin
from django.contrib.admin.widgets import AdminTextareaWidget
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from content.models import (
    Craft,
    CraftStep,
    Hero,
    PopularSearch,
    Post,
    PostSection,
    Room,
    SelectedPiece,
    Spotlight,
    Story,
    Topic,
)
from content.prose import to_plain
from content.services import update_post_text


@admin.display(description="Image")
def preview(obj) -> str:
    if not obj.picture:
        return ""
    return format_html('<img src="{}" style="height: 60px;">', obj.picture.src)


@admin.register(Hero)
class HeroAdmin(admin.ModelAdmin):
    list_display = [preview, "title", "product", "is_active", "sortable_order"]
    list_display_links = [preview, "title"]
    list_editable = ["sortable_order"]
    list_filter = ["is_active"]
    list_select_related = ["product"]
    search_fields = ["title", "text"]
    autocomplete_fields = ["product"]


@admin.register(Spotlight)
class SpotlightAdmin(admin.ModelAdmin):
    list_display = [preview, "title", "product", "is_active"]
    list_display_links = [preview, "title"]
    list_filter = ["is_active"]
    list_select_related = ["product"]
    search_fields = ["title", "text", "product__name"]
    autocomplete_fields = ["product"]
    fieldsets = [
        (None, {"fields": ["product", "title", "text", "button_label", "is_active"]}),
        (
            "Photos",
            {
                "description": "An upright photo (4:5) for phones and screens up to "
                "1536 px, and a landscape one (4:3) for wider screens; empty uses the "
                "upright one. Keep the piece in the middle; the edges are cropped. The "
                "detail is the small photo that overlaps the edge on desktop.",
                "fields": ["image", "wide_image", "alt", "detail_image", "detail_alt"],
            },
        ),
    ]


@admin.register(SelectedPiece)
class SelectedPieceAdmin(admin.ModelAdmin):
    list_display = [preview, "product", "sortable_order"]
    list_display_links = [preview, "product"]
    list_editable = ["sortable_order"]
    list_select_related = ["product"]
    search_fields = ["product__name"]
    autocomplete_fields = ["product"]


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = [preview, "title", "product", "category", "sortable_order"]
    list_display_links = [preview, "title"]
    list_editable = ["sortable_order"]
    list_select_related = ["product", "category"]
    search_fields = ["title", "text", "product__name"]
    autocomplete_fields = ["product", "category"]


@admin.register(Story)
class StoryAdmin(admin.ModelAdmin):
    list_display = [preview, "title", "product"]
    list_display_links = [preview, "title"]
    list_select_related = ["product"]
    search_fields = ["title", "text", "product__name"]
    autocomplete_fields = ["product"]
    fieldsets = [
        (None, {"fields": ["product", "title", "text", "image", "alt"]}),
        (
            "Aside",
            {
                "description": "A short note beside the story, such as who the "
                "figure is.",
                "fields": ["aside_title", "aside_lead", "aside_text"],
            },
        ),
        ("Size", {"fields": ["size_text"]}),
    ]


class CraftStepInline(admin.TabularInline):
    model = CraftStep
    extra = 0


@admin.register(Craft)
class CraftAdmin(admin.ModelAdmin):
    list_display = [preview, "title", "material"]
    list_display_links = [preview, "title"]
    list_select_related = ["material__attribute"]
    search_fields = ["title", "text", "material__name"]
    autocomplete_fields = ["material"]
    inlines = [CraftStepInline]


@admin.register(PopularSearch)
class PopularSearchAdmin(admin.ModelAdmin):
    list_display = ["term", "sortable_order"]
    list_editable = ["sortable_order"]
    search_fields = ["term"]


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ["name", "text", "sortable_order"]
    list_editable = ["sortable_order"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}


class PostSectionInline(admin.StackedInline):
    model = PostSection
    extra = 0
    fieldsets = [
        (None, {"fields": [("heading", "sortable_order"), "text", "quote"]}),
        (
            "Photo",
            {
                "classes": ["collapse"],
                "fields": ["image", "alt", "caption", "image_layout"],
            },
        ),
    ]
    formfield_overrides = {
        models.TextField: {"widget": AdminTextareaWidget(attrs={"rows": 8})}
    }


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    list_display = [preview, "headline", "topic", "state", "published_at"]
    list_display_links = [preview, "headline"]
    list_filter = ["topic"]
    list_select_related = ["topic"]
    search_fields = ["title", "standfirst", "body_text"]
    prepopulated_fields = {"slug": ["title"]}
    autocomplete_fields = ["products"]
    fieldsets = [
        (
            None,
            {"fields": ["title", "slug", "topic", "standfirst", ("image", "alt")]},
        ),
        ("Publishing", {"fields": ["published_at"]}),
        ("Pieces in this story", {"fields": ["products"]}),
    ]
    inlines = [PostSectionInline]
    formfield_overrides = {
        models.TextField: {"widget": AdminTextareaWidget(attrs={"rows": 3})}
    }

    @admin.display(description="Title", ordering="title")
    def headline(self, obj: Post) -> str:
        return to_plain(obj.title)

    @admin.display(description="State")
    def state(self, obj: Post) -> str:
        if obj.published_at is None:
            return "Draft"
        return "Scheduled" if obj.published_at > timezone.now() else "Published"

    def view_on_site(self, obj: Post) -> str:
        return reverse("blog:post", args=[obj.slug])

    def save_related(self, request, form, formsets, change) -> None:
        super().save_related(request, form, formsets, change)
        update_post_text(post=form.instance)
