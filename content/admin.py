from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.widgets import AdminIntegerFieldWidget, AdminTextareaWidget
from django.core.exceptions import PermissionDenied
from django.core.files.base import File
from django.core.paginator import Paginator
from django.db import models
from django.forms import ModelForm
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import pluralize
from django.template.response import TemplateResponse
from django.urls import URLPattern, path, reverse
from django.utils import timezone
from django.utils.csp import CSP
from django.utils.html import format_html
from django.utils.http import content_disposition_header, urlencode
from django.utils.text import slugify
from django.views.decorators.csp import csp_report_only_override

from common.requests import read_query
from content import services
from content.documents import get_attr
from content.draft_file import WORD_PROCESSORS
from content.exceptions import UnreadableDraftError
from content.models import (
    CompanyPiece,
    Craft,
    CraftStep,
    Hero,
    PairVote,
    PiecePair,
    Post,
    PostDraft,
    Room,
    SelectedPiece,
    Spotlight,
    Story,
    Topic,
)
from content.selectors import (
    UNTITLED,
    StoryRow,
    StoryState,
    annotate_pair_votes,
    count_finished_stories,
    get_draft_file,
    get_row_pictures,
    get_working_copy,
    has_written_stories,
    is_public,
    list_deleted_stories,
    list_facts,
    list_rows,
)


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
    list_display = [preview, "title", "collection", "product", "sortable_order"]
    list_display_links = [preview, "title"]
    list_editable = ["sortable_order"]
    list_select_related = ["product", "collection"]
    search_fields = ["title", "product__name"]
    autocomplete_fields = ["product", "collection"]
    fields = [
        "collection",
        "title",
        "image",
        "alt",
        "product",
        "pin_left",
        "pin_top",
        "sortable_order",
    ]


@admin.register(PiecePair)
class PiecePairAdmin(admin.ModelAdmin):
    list_display = [
        "question",
        "left",
        "right",
        "left_share",
        "right_share",
        "neither",
        "votes",
        "last_vote",
        "is_active",
        "sortable_order",
    ]
    list_editable = ["sortable_order"]
    list_filter = ["is_active"]
    list_select_related = ["left", "right"]
    search_fields = ["question", "left__name", "right__name"]
    autocomplete_fields = ["left", "right"]
    fields = [
        "question",
        "left",
        "left_image",
        "right",
        "right_image",
        "is_active",
        "sortable_order",
    ]

    def get_queryset(self, request: HttpRequest) -> models.QuerySet:
        return annotate_pair_votes(pairs=super().get_queryset(request))

    def get_readonly_fields(
        self, request: HttpRequest, obj: PiecePair | None = None
    ) -> list[str]:
        """Lock the two pieces once a vote was given, because it was given for them."""
        return (
            ["left", "right"]
            if obj and PairVote.objects.filter(pair=obj).exists()
            else []
        )

    def save_model(
        self, request: HttpRequest, obj: PiecePair, form: ModelForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        services.prepare_figures(product_ids=[obj.left_id, obj.right_id])

    @admin.display(description="For left")
    def left_share(self, obj) -> str:
        return _share(obj.left_votes, obj.left_votes + obj.right_votes)

    @admin.display(description="For right")
    def right_share(self, obj) -> str:
        return _share(obj.right_votes, obj.left_votes + obj.right_votes)

    @admin.display(description="Neither", ordering="neither_votes")
    def neither(self, obj) -> int:
        return obj.neither_votes

    @admin.display(description="Votes")
    def votes(self, obj) -> int:
        return obj.left_votes + obj.right_votes + obj.neither_votes

    @admin.display(description="Last vote", ordering="last_vote_at")
    def last_vote(self, obj):
        return obj.last_vote_at


def _share(votes: int, total: int) -> str:
    return f"{votes / total:.0%} ({votes})" if total else ""


@admin.register(PairVote)
class PairVoteAdmin(admin.ModelAdmin):
    list_display = ["last_updated_at", "pair", "kept"]
    list_filter = ["choice", "pair"]
    list_select_related = ["pair__left", "pair__right"]
    date_hierarchy = "created_at"

    @admin.display(description="Kept")
    def kept(self, obj: PairVote) -> str:
        if obj.choice == PairVote.Choice.NEITHER:
            return obj.get_choice_display()
        return str(getattr(obj.pair, obj.choice))

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: PairVote | None = None
    ) -> bool:
        return False


@admin.register(CompanyPiece)
class CompanyPieceAdmin(admin.ModelAdmin):
    list_display = ["product", "line", "height", "sortable_order"]
    list_editable = ["sortable_order"]
    list_select_related = ["product"]
    search_fields = ["product__name", "line"]
    autocomplete_fields = ["product"]

    def save_model(
        self, request: HttpRequest, obj: CompanyPiece, form: ModelForm, change: bool
    ) -> None:
        super().save_model(request, obj, form, change)
        services.prepare_figures(product_ids=[obj.product_id])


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


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ["name", "heading", "colour", "is_listed", "sortable_order"]
    list_editable = ["sortable_order"]
    search_fields = ["name", "heading"]
    prepopulated_fields = {"slug": ["name"]}
    readonly_fields = ["is_listed"]
    formfield_overrides = {
        models.PositiveIntegerField: {
            "widget": AdminIntegerFieldWidget({"aria-label": "Sortable order"})
        }
    }
    fieldsets = [
        (None, {"fields": ["name", "slug", "colour", "text", "sortable_order"]}),
        ("Its page", {"fields": ["heading", "introduction"]}),
        (
            "Search engines",
            {"fields": ["search_title", "search_description", "is_listed"]},
        ),
    ]

    def get_form(
        self,
        request: HttpRequest,
        obj: Topic | None = None,
        change: bool = False,
        **kwargs: Any,
    ) -> type[ModelForm]:
        """Give the fields that hold a sentence or two the room for it."""
        wide = {"text": _two_lines(), "search_description": _two_lines()}
        return super().get_form(request, obj, change=change, widgets=wide, **kwargs)

    def save_model(
        self, request: HttpRequest, obj: Topic, form: ModelForm, change: bool
    ) -> None:
        """Save the topic; a changed address keeps leading to it."""
        super().save_model(request, obj, form, change)
        old_slug = form.initial.get("slug", "") if change else ""
        services.remember_topic_slug(topic=obj, old_slug=old_slug)

    def get_deleted_objects(
        self, objs: Iterable[Topic], request: HttpRequest
    ) -> tuple[list[Any], dict[str, int], set[str], list[Any]]:
        """Hold a topic back for the drafts in it too, which name it in their text."""
        topics = list(objs)
        deleted, counts, missing, protected = super().get_deleted_objects(
            topics, request
        )
        named = PostDraft.objects.filter(data__topic__in=[row.pk for row in topics])
        drafts = named.exclude(post__topic__in=topics).select_related("post")
        held = [
            format_html(
                'Draft: <a href="{}">{}</a>',
                reverse("admin:content_post_change", args=[draft.post_id]),
                draft.post.title or UNTITLED,
            )
            for draft in drafts
        ]
        return deleted, counts, missing, [*protected, *held]


def _two_lines() -> AdminTextareaWidget:
    return AdminTextareaWidget({"rows": 2})


@dataclass(frozen=True, slots=True)
class RowFilter:
    """A part of the stories, and the words for it when it holds none."""

    name: str
    label: str
    empty: str
    holds: Callable[[StoryRow], bool]


DRAFTS = {StoryState.DRAFT, StoryState.OFFLINE}
FILTERS = [
    RowFilter("", "All", "No stories yet.", lambda _: True),
    RowFilter("drafts", "Drafts", "No drafts.", lambda row: row.state in DRAFTS),
    RowFilter(
        "scheduled",
        "Scheduled",
        "Nothing is scheduled.",
        lambda row: row.state == StoryState.SCHEDULED,
    ),
    RowFilter(
        "public",
        "Public",
        "No story is public.",
        lambda row: row.state == StoryState.PUBLIC,
    ),
    RowFilter(
        "look",
        "Needs a look",
        "No story needs a look.",
        lambda row: bool(row.reasons) and row.state not in DRAFTS,
    ),
]
STORIES_ON_PAGE = 50
NOTE = "journal_note"
WRITING_POLICY = {
    **settings.SECURE_CSP_REPORT_ONLY,
    "img-src": [*settings.SECURE_CSP_REPORT_ONLY["img-src"], "blob:"],
    "frame-src": [CSP.SELF],
}


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """The list of the stories and the pages on which one begins and is written.

    A story is started, changed, deleted and brought back through content.services, so
    this class offers none of the forms of the admin for it.
    """

    def get_urls(self) -> list[URLPattern]:
        view = self.admin_site.admin_view
        write_view = csp_report_only_override(WRITING_POLICY)(view(self.write_view))
        return [
            path("", view(self.changelist_view), name="content_post_changelist"),
            path("add/", view(self.add_view), name="content_post_add"),
            path("bring-in/", view(self.bring_in_view), name="content_post_bring_in"),
            path(
                "signed-in/", view(self.signed_in_view), name="content_post_signed_in"
            ),
            path("<int:pk>/change/", write_view, name="content_post_change"),
            path("<int:pk>/file/", view(self.file_view), name="content_post_file"),
            path(
                "<int:pk>/restore/",
                view(self.restore_view),
                name="content_post_restore",
            ),
        ]

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:
        """Leave out the link that adds a story: the list has a button for it."""
        return {**super().get_model_perms(request), "add": False}

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """List the stories with what each still needs, those to work on first."""
        self._demand(self.has_view_or_change_permission(request))
        query = read_query(request)
        found = list_rows(query=query)
        name = request.GET.get("state", "")
        chosen = next((row for row in FILTERS if row.name == name), FILTERS[0])
        page = Paginator(
            [row for row in found if chosen.holds(row)], STORIES_ON_PAGE
        ).get_page(request.GET.get("p"))
        pictures = get_row_pictures(rows=page.object_list)
        deleted = [] if chosen.name else list_deleted_stories(query=query)
        context = {
            **self.admin_site.each_context(request),
            "opts": self.opts,
            "title": "Journal stories",
            "query": query,
            "chosen": chosen,
            "filters": [
                {"name": row.name, "label": _write_label(row, found)} for row in FILTERS
            ],
            "page": page,
            "rows": [(row, pictures.get(row.pk)) for row in page.object_list],
            "deleted": [
                (post, post.deleted_at + services.DELETED_FOR)
                for post in deleted
                if post.deleted_at
            ],
            "finished": count_finished_stories(),
            "is_first_day": not has_written_stories(),
            "is_copy": settings.DEBUG,
            "untitled": UNTITLED,
            "this_year": timezone.localdate().year,
            "may_add": self.has_add_permission(request),
            "may_delete": self.has_delete_permission(request),
        }
        return TemplateResponse(request, "admin/content/post/change_list.html", context)

    def write_view(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Render the page on which a story is written; it loads the story itself.

        Under WRITING_POLICY it may show the preview in a frame, and a photo before the
        server has it.
        """
        self._demand(self.has_view_or_change_permission(request))
        post = get_object_or_404(Post, pk=pk)
        note = request.session.get(NOTE, {})
        if note.get("story") == pk:
            del request.session[NOTE]
        context = {
            "title": get_working_copy(post=post)["title"] or UNTITLED,
            "state_url": reverse("blog:write", args=[pk]),
            "sign_in_url": _write_sign_in(request.path),
            "note": note.get("text", "") if note.get("story") == pk else "",
        }
        return render(request, "admin/content/post/write.html", context)

    def signed_in_view(self, request: HttpRequest) -> HttpResponse:
        """Tell somebody who signed in again in a new tab to go back to the story."""
        return render(request, "admin/content/post/signed_in.html")

    def add_view(
        self,
        request: HttpRequest,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        """Start a story and open it."""
        self._demand(self.has_add_permission(request))
        if request.method != "POST":
            return redirect("admin:content_post_changelist")
        return redirect("admin:content_post_change", services.start_story().pk)

    def bring_in_view(self, request: HttpRequest) -> HttpResponse:
        """Ask for the file of a draft, and open the story that it becomes."""
        self._demand(self.has_add_permission(request))
        context = {
            **self.admin_site.each_context(request),
            "opts": self.opts,
            "title": "Bring in a draft",
        }
        file = request.FILES.get("file")
        if request.method == "POST" and file is None:
            context["error"] = "No file was chosen."
        elif file is not None:
            try:
                post = services.bring_in_draft(file=file)
            except UnreadableDraftError as error:
                context["is_other_text"] = _is_other_text(file)
                context["error"] = error.messages[0]
            else:
                text = _describe_arrival(post)
                request.session[NOTE] = {"story": post.pk, "text": text}
                return redirect("admin:content_post_change", post.pk)
        return TemplateResponse(request, "admin/content/post/bring_in.html", context)

    def file_view(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Send the working copy of a story as a file, which can be brought in again."""
        self._demand(self.has_view_or_change_permission(request))
        post = get_object_or_404(Post, pk=pk)
        draft = get_draft_file(post=post)
        name = slugify(draft["story"]["title"])[:60] or f"story-{post.pk}"
        header = content_disposition_header(as_attachment=True, filename=f"{name}.json")
        return JsonResponse(
            draft,
            json_dumps_params={"ensure_ascii": False, "indent": 2},
            headers={"Content-Disposition": header, "Cache-Control": "no-store"},
        )

    def restore_view(self, request: HttpRequest, pk: int) -> HttpResponse:
        """Bring a deleted story back."""
        self._demand(self.has_delete_permission(request))
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        services.restore_story(post=get_object_or_404(Post, pk=pk))
        messages.success(request, "The story is a draft again.")
        return redirect("admin:content_post_changelist")

    def _demand(self, is_allowed: bool) -> None:
        if not is_allowed:
            raise PermissionDenied


def _write_label(chosen: RowFilter, rows: list[StoryRow]) -> str:
    """Return the words on a filter; the one that asks for work says how much."""
    count = sum(chosen.holds(row) for row in rows) if chosen.name == "look" else 0
    return f"{chosen.label}, {count}" if count else chosen.label


def _write_sign_in(address: str) -> str:
    """Return the address of the sign-in page that leads on to another."""
    return f"{reverse('admin:login')}?{urlencode({'next': address})}"


def _describe_arrival(post: Post) -> str:
    """Return what the writer reads over a story that came from a file."""
    arrival = getattr(post, "arrival", services.Arrival.NEW)
    data = get_working_copy(post=post)
    gaps = [node for node in data["body"]["content"] if node["type"] == "gap"]
    photos = sum(get_attr(node, "kind") == "photo" for node in gaps)
    places = len(gaps) - photos
    facts = sum(not fact.is_checked for fact in list_facts(data=data))
    parts = [
        (facts, f"fact{pluralize(facts)} to check"),
        (places, f"place{pluralize(places)} to settle"),
        (photos, f"place{pluralize(photos)} for your own photo{pluralize(photos)}"),
    ]
    counts = ", ".join(f"{count} {words}" for count, words in parts if count)
    opening = "The draft is here."
    if arrival == services.Arrival.BESIDE:
        place = "public" if is_public(post=post) else "scheduled"
        opening = (
            f"This draft is for “{post.title}”, which is {place}. It waits there as "
            "changes until you publish them."
        )
    elif arrival == services.Arrival.SECOND:
        opening = (
            "You have already worked on a draft of this story, so this file became a "
            "second one."
        )
    return f"{opening} {counts}." if counts else opening


def _is_other_text(file: File) -> bool:
    """Return whether a file is no draft at all, but a text to paste into a story."""
    file.seek(0)
    start = file.read(200).lstrip(b"\xef\xbb\xbf \t\r\n")
    return start.startswith(WORD_PROCESSORS) or start[:1] not in (b"", b"{")
