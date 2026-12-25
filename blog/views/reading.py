from typing import Any

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.utils.csp import CSP
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csp import csp_report_only_override
from django.views.decorators.http import require_GET

from analytics.events import Event, page_events
from blog.access import may
from blog.listing import (
    PageGoneError,
    get_front_context,
    get_newest_context,
    get_topic_context,
)
from blog.markup import list_data
from blog.origin import read_origin
from blog.story import get_story_context
from common.htmx import redirect_page, render_page
from common.requests import read_id
from common.seo import moved_permanently
from content.days import read_clock
from content.models import Post, Topic
from content.selectors import (
    get_moved_topic,
    get_public_copy,
    get_working_copy,
    has_stories_without_sources,
    is_public,
    is_scheduled,
    read_story_address,
)
from content.services import fill_post

FRAMED = {**settings.SECURE_CSP_REPORT_ONLY, "frame-ancestors": [CSP.SELF]}


def index(request: HttpRequest) -> HttpResponse:
    """Render the front page of the Journal: the stories, newest first.

    ?page=n shows the stories that follow the first page, and leads to the first when
    the list is shorter. htmx gets only the rows of that page, to set them under the
    ones that are there.
    """
    try:
        context = get_front_context(request=request)
    except PageGoneError:
        return redirect_page(request, "blog:index")
    except Http404:
        return _missing(request)
    context["structured_data"] = list_data()
    return render_page(request, "blog/pages/index.html", context, partial="stories")


def topic(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the page of a topic, or lead from its former address to its own."""
    found = Topic.objects.filter(slug=slug).first()
    if found is None:
        moved = get_moved_topic(slug=slug)
        if moved is None:
            return _missing(request)
        return _lead_to(request, reverse("blog:topic", args=[moved.slug]))
    try:
        context = get_topic_context(request=request, topic=found)
    except PageGoneError:
        return redirect_page(request, "blog:topic", found.slug)
    except Http404:
        return _missing(request)
    context["structured_data"] = list_data(topic=found)
    return render_page(request, "blog/pages/topic.html", context, partial="stories")


def story(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a story.

    A former address leads to the story, and that of one taken offline to the story in
    its place, or says that it is gone. A draft shows to signed-in staff only.
    """
    address = read_story_address(slug=slug)
    if address.moved_to is not None:
        return _lead_to(request, reverse("blog:post", args=[address.moved_to.slug]))
    if address.post is None:
        draft = Post.objects.filter(slug=slug, deleted_at=None).first()
        if draft is not None and may(request, "view"):
            return redirect("blog:preview", draft.pk)
        return _gone(request, slug) if address.is_gone else _missing(request)
    post = address.post
    context = get_story_context(post=post)
    context["analytics_events"] = page_events(
        Event.STORY_VIEWED, **context["properties"], origin=read_origin(request)
    )
    return render(request, "blog/pages/story.html", context)


@staff_member_required
@xframe_options_sameorigin
@csp_report_only_override(FRAMED)
@require_GET
def preview(request: HttpRequest, pk: int) -> HttpResponse:
    """Render the working copy of a story as readers will see it.

    ?version= shows an older version instead. The writing screen shows the page in a
    frame.
    """
    if not may(request, "view"):
        raise PermissionDenied
    post = get_object_or_404(Post.objects.select_related("topic"), pk=pk)
    number = read_id(request, "version")
    if number is None:
        data = get_working_copy(post=post)
    else:
        data = get_object_or_404(post.versions, pk=number).data
    note = _get_note(post, data)
    fill_post(post=post, data=data)
    if not post.slug:
        post.slug = "draft"
    context = get_story_context(post=post, data=data)
    context["note"] = note
    response = render(request, "blog/pages/story.html", context)
    patch_cache_control(response, no_store=True)
    return response


def how_we_write(request: HttpRequest) -> HttpResponse:
    """Render the page about who writes the Journal and how it is checked."""
    context = {
        **get_newest_context(),
        "has_unsourced": has_stories_without_sources(),
    }
    return render(request, "blog/pages/how.html", context)


def _missing(request: HttpRequest) -> HttpResponse:
    """Render the page for an address of the Journal at which nothing stands."""
    return render(request, "blog/pages/missing.html", get_newest_context(), status=404)


def _lead_to(request: HttpRequest, path: str) -> HttpResponse:
    """Lead from a former address to the present one, for good.

    Browsers ask again each time all the same, because an address can come back.
    """
    response = moved_permanently(request, path)
    patch_cache_control(response, no_cache=True)
    return response


def _gone(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the page for a story that was taken offline, until it comes back."""
    post = Post.objects.filter(slug=slug).select_related("topic").first()
    context = get_newest_context(topic=post.topic if post else None)
    response = render(request, "blog/pages/gone.html", context, status=410)
    patch_cache_control(response, no_cache=True)
    return response


def _get_note(post: Post, data: dict[str, Any]) -> str:
    """Return what staff read above a story that readers do not see like this."""
    start = post.published_at
    if start and is_scheduled(post=post) and data == get_public_copy(post=post):
        day = read_clock(moment=start)
        return (
            f"Goes public on {day.day} {day:%B %Y, %H:%M} ({day:%Z}). Until then only "
            "signed-in staff can see this page."
        )
    if start and is_public(post=post):
        day = read_clock(moment=post.changed_at or start)
        return f"Preview. Readers see the version of {day.day} {day:%B %Y}."
    return "Draft. Only signed-in staff can see this page."
