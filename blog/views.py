import json
from typing import Any

from django.conf import settings
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.utils.safestring import SafeString, mark_safe
from django.views.decorators.http import require_POST

from catalog.selectors import list_products
from common.htmx import render_page, wants_fragment
from content.models import Post, PostSection, Topic
from content.prose import reading_minutes, to_plain
from content.selectors import list_posts, search_posts
from suppliers.selectors import annotate_sold_out

FRONT_SIZE = 8
SIDE_SIZE = 4
MORE_SIZE = 6
RESULTS_SIZE = 12
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
SITE_NAME = "sculpturesly"
JSON_ESCAPES = {ord("<"): "\\u003C", ord(">"): "\\u003E", ord("&"): "\\u0026"}


def index(request: HttpRequest, slug: str | None = None) -> HttpResponse:
    """Render the journal: the published stories, of one topic when slug is given.

    The newest story leads, four stand beside it and the rest follow in rows.
    ?q= lists the stories that match it instead, best match first, each with the
    passage that matches. ?page=n shows the first n pages at once, so a reloaded or
    shared link restores what "show more" loaded. htmx gets only what is under the
    nameplate, and the URL of what it shows.
    """
    topic = get_object_or_404(Topic, slug=slug) if slug else None
    query = _search_query(request)
    if len(query) < MIN_QUERY_LENGTH:
        query = ""
    posts = search_posts(query=query, topic=topic) if query else list_posts(topic=topic)
    total = posts.count()
    first, more = (RESULTS_SIZE, RESULTS_SIZE) if query else (FRONT_SIZE, MORE_SIZE)
    page = _page_number(request, total=total, first=first, more=more)
    shown = min(first + (page - 1) * more, total)
    stories = list(posts[:shown])
    path = reverse("blog:topic", args=[topic.slug]) if topic else reverse("blog:index")
    suffix = f"?{urlencode({'q': query})}" if query else ""
    context = {
        "title": _index_title(topic=topic, query=query),
        "topic": topic,
        "topics": _topics(),
        "query": query,
        "path": path,
        "suffix": suffix,
        "canonical": _absolute(path),
        "total": total,
        "shown": shown,
        "next_url": _page_url(path, query=query, page=page + 1)
        if shown < total
        else "",
        "results": stories if query else [],
        "lead": None if query or not stories else stories[0],
        "side": [] if query else stories[1 : 1 + SIDE_SIZE],
        "more": [] if query else stories[1 + SIDE_SIZE :],
    }
    response = render_page(
        request, "blog/pages/index.html", context, partial="fragment"
    )
    if wants_fragment(request):
        response["HX-Replace-Url"] = _page_url(path, query=query, page=page)
    return response


def post(request: HttpRequest, slug: str) -> HttpResponse:
    """Render one story with the pieces it mentions and the story to read next.

    A draft or a story scheduled for later is shown to signed-in staff only, marked
    as a draft.
    """
    story = get_object_or_404(
        Post.objects.select_related("topic").defer("body_text", "search_vector"),
        slug=slug,
    )
    is_live = story.published_at is not None and story.published_at <= timezone.now()
    if not is_live and not request.user.is_staff:
        raise Http404
    context = _story_context(
        post=story,
        sections=list(story.sections.all()),
        product_ids=list(story.products.values_list("pk", flat=True)),
    )
    context["is_draft"] = not is_live
    if is_live:
        context["structured_data"] = _structured_data(post=story)
    return render(request, "blog/pages/post.html", context)


@require_POST
@staff_member_required
def preview(request: HttpRequest) -> HttpResponse:
    """Return the story being edited in the admin as a page, saving nothing.

    The admin's post form and section forms are filled with the posted fields. A
    field that does not validate keeps its saved value, a section ticked for
    deletion is left out and a photo not yet uploaded is missing. ?id= names the
    post being changed; without it the story is a new one. The page comes as JSON
    under html, for the admin to show in a frame.
    """
    model_admin = admin.site.get_model_admin(Post)
    saved = Post.objects.filter(pk=_post_id(request)).first()
    is_allowed = (
        model_admin.has_add_permission(request)
        if saved is None
        else model_admin.has_change_permission(request, saved)
    )
    if not is_allowed:
        raise PermissionDenied
    form = model_admin.get_form(request, saved, change=saved is not None)(
        request.POST, instance=saved
    )
    form.is_valid()
    story = form.instance
    sections = []
    for formset_class, _ in model_admin.get_formsets_with_inlines(request, saved):
        if formset_class.model is not PostSection:
            continue
        formset = formset_class(
            request.POST, instance=story, prefix=formset_class.get_default_prefix()
        )
        sections = _typed_sections(forms=formset.forms)
    story.reading_minutes = reading_minutes(
        " ".join([story.standfirst, *(to_plain(part.text) for part in sections)])
    )
    pieces = form.cleaned_data.get("products") or []
    context = _story_context(
        post=story, sections=sections, product_ids=[piece.pk for piece in pieces]
    )
    context["is_preview"] = True
    html = render_to_string("blog/pages/post.html", context, request=request)
    return JsonResponse({"html": html})


def _story_context(
    *, post: Post, sections: list[PostSection], product_ids: list[int]
) -> dict[str, Any]:
    """Collect what the story page shows besides the post and its sections."""
    pieces = []
    if product_ids:
        pieces = annotate_sold_out(
            products=list_products().filter(pk__in=product_ids)
        ).order_by("is_sold_out", "-published_at", "-pk")
    others = list_posts().exclude(pk=post.pk)
    older = None
    if post.published_at is not None:
        older = others.filter(published_at__lt=post.published_at).first()
    return {
        "post": post,
        "sections": sections,
        "pieces": pieces,
        "next": older or others.first(),
        "canonical": _absolute(reverse("blog:post", args=[post.slug]))
        if post.slug
        else "",
        "share_image": _absolute(post.picture.src) if post.picture else "",
    }


def _typed_sections(*, forms: list[Any]) -> list[PostSection]:
    """Return the sections the admin's section forms hold, unsaved and in order."""
    sections = []
    for form in forms:
        form.is_valid()
        if form.cleaned_data.get("DELETE"):
            continue
        if form.instance.pk is None and not form.has_changed():
            continue
        sections.append(form.instance)
    return sorted(sections, key=lambda section: section.sortable_order)


def _structured_data(*, post: Post) -> SafeString:
    """Return the story as schema.org BlogPosting JSON, safe inside a script tag."""
    data = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": to_plain(post.title),
        "description": post.standfirst,
        "articleSection": post.topic.name,
        "datePublished": post.published_at.isoformat(),
        "dateModified": post.last_updated_at.isoformat(),
        "image": [_absolute(post.picture.src)],
        "mainEntityOfPage": _absolute(reverse("blog:post", args=[post.slug])),
        "publisher": {"@type": "Organization", "name": SITE_NAME},
    }
    return mark_safe(json.dumps(data).translate(JSON_ESCAPES))


def _absolute(path: str) -> str:
    """Return the full address of a path on the site."""
    return f"{settings.SITE_URL}{path}"


def _topics() -> list[Topic]:
    """Return the topics that have a published story, each with its count as stories."""
    is_published = Q(posts__published_at__lte=timezone.now())
    return list(
        Topic.objects.annotate(stories=Count("posts", filter=is_published))
        .filter(stories__gt=0)
        .order_by("sortable_order", "pk")
    )


def _index_title(*, topic: Topic | None, query: str) -> str:
    """Name the journal page by its search and topic for the title bar."""
    parts = [f"“{query}”" if query else "", topic.name if topic else "", "The Journal"]
    return " · ".join(part for part in parts if part)


def _search_query(request: HttpRequest) -> str:
    """Read ?q= with its spaces collapsed, cut to MAX_QUERY_LENGTH characters."""
    return " ".join(request.GET.get("q", "").split())[:MAX_QUERY_LENGTH]


def _page_number(request: HttpRequest, *, total: int, first: int, more: int) -> int:
    """Read the page query parameter, kept between 1 and the last page."""
    last = 1 + -(-max(total - first, 0) // more)
    try:
        return min(max(int(request.GET.get("page", 1)), 1), last)
    except ValueError:
        return 1


def _page_url(path: str, *, query: str, page: int) -> str:
    """Return path with the query of that search and page, leaving out the defaults."""
    params = {}
    if query:
        params["q"] = query
    if page > 1:
        params["page"] = page
    return f"{path}?{urlencode(params)}" if params else path


def _post_id(request: HttpRequest) -> int | None:
    """Read the id query parameter; None when it is missing or no number."""
    try:
        return int(request.GET["id"])
    except (KeyError, ValueError):
        return None
