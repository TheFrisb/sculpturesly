from django.contrib import admin
from django.utils.html import format_html

from content.models import (
    Craft,
    CraftStep,
    Hero,
    PopularSearch,
    Room,
    SelectedPiece,
    Spotlight,
    Story,
)


@admin.display(description="Image")
def preview(obj) -> str:
    if not obj.picture:
        return ""
    return format_html('<img src="{}" style="height: 60px;">', obj.picture.src)


@admin.register(Hero)
class HeroAdmin(admin.ModelAdmin):
    list_display = [preview, "title", "product", "is_active"]
    list_display_links = [preview, "title"]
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
