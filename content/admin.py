from django.contrib import admin
from django.utils.html import format_html

from content.models import Hero, Room, SelectedPiece, Spotlight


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
