"""What the writing screen asks for and sends while a story is being written."""

from collections.abc import Callable
from typing import Any

from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404

from blog.access import may
from blog.answers import (
    BadRequestError,
    Values,
    in_json,
    read_choice,
    read_day,
    read_flag,
    read_ids,
    read_json,
    read_moment,
    read_number,
    read_optional_id,
    read_text,
)
from blog.cards import (
    Card,
    make_cutout,
    make_page_cards,
    make_photo_cards,
    make_piece_cards,
    make_story_cards,
    shrink,
)
from blog.working import get_state, get_text_state, list_stories_with_photo
from catalog.models import Product, ProductImage
from common.requests import read_id, read_query
from content.documents import check_document, get_attrs, get_mentions
from content.exceptions import UnreadablePhotoError
from content.models import PieceCutout, Post, PostPhoto
from content.services import (
    confirm_story,
    cut_piece,
    delete_story,
    describe_photo,
    discard_changes,
    keep_photo,
    publish_story,
    put_back_version,
    restore_story,
    save_draft,
    set_text_aside,
    take_offline,
    turn_photo,
    undo_publishing,
)
from discovery.selectors import (
    find_targets,
    get_piece_row,
    get_story_parts,
    get_story_photos,
)
from discovery.services import check_stories

KINDS = ("page", "piece", "story")
TARGETS = 8
MOST_TARGETS = 50
PHOTOS_ON_PAGE = 24
WINDOW_LETTERS = 40
NOTE_LETTERS = 200
FIELD_LETTERS = 5000
PHOTO_TEXTS = (
    "alt",
    "origin",
    "maker",
    "title",
    "year",
    "holder",
    "address",
    "licence",
)


@in_json(GET="view", POST="change")
def story(request: HttpRequest, pk: int) -> HttpResponse:
    """Answer with everything known of a story, or keep its working copy.

    Every save also renews the sign-in, so that it does not end in the middle of
    writing.
    """
    post = get_object_or_404(Post, pk=pk)
    if request.method == "GET":
        return _answer_state(request, post)
    values = read_json(request)
    draft = save_draft(
        post=post,
        data=_read_data(values),
        is_chosen=read_flag(values, "is_chosen"),
        **_read_window(values),
    )
    request.session.modified = True
    return JsonResponse(get_text_state(post=draft.post, draft=draft))


def _read_right(*, action: str, **_: Any) -> str:
    return "delete" if action in {"delete", "undelete"} else "change"


@in_json(POST=_read_right)
def act(request: HttpRequest, pk: int, action: str) -> HttpResponse:
    """Publish a story, undo that, or do another of ACTIONS, and answer its state."""
    run = ACTIONS.get(action)
    if run is None:
        raise Http404
    run(get_object_or_404(Post, pk=pk), read_json(request))
    return _answer_state(request, get_object_or_404(Post, pk=pk))


@in_json(GET="view")
def search(request: HttpRequest) -> HttpResponse:
    """Find what words can link to: pages in the shop, pieces and stories."""
    query = read_query(request)
    kinds = request.GET.get("kinds", ",".join(KINDS)).split(",")
    if not set(kinds) <= set(KINDS):
        raise BadRequestError("kinds holds something else than page, piece and story.")
    limit = read_id(request, "limit") or TARGETS
    found = find_targets(
        query=query,
        kinds=kinds,
        limit=min(max(limit, 1), MOST_TARGETS),
        without=read_id(request, "without"),
    )
    groups = [
        ("page", make_page_cards(pages=found.pages), found.page_count),
        ("piece", make_piece_cards(pieces=found.pieces, sku=query), found.piece_count),
        ("story", make_story_cards(posts=found.stories), found.story_count),
    ]
    return JsonResponse(
        {
            "groups": [
                {"kind": kind, "cards": cards, "count": count}
                for kind, cards, count in groups
                if cards
            ],
            "hidden": found.hidden,
        }
    )


@in_json(POST="view")
def row(request: HttpRequest) -> HttpResponse:
    """Answer with the pieces that a row in a story shows, by its rule or picked."""
    values = read_json(request)
    shown = read_ids(values, "shown")
    attrs = {name: value for name, value in values.items() if name != "shown"}
    node = {"type": "pieceRow", "attrs": attrs}
    document = {"type": "doc", "content": [node]}
    check_document(document=document)
    parts = get_story_parts(mentions=get_mentions(document=document))
    found = get_piece_row(attrs=get_attrs(node), parts=parts, shown=shown)
    pages = make_page_cards(pages=[found.page] if found.page else [])
    return JsonResponse(
        {
            "total": found.total,
            "cards": make_piece_cards(pieces=found.pieces),
            "page": pages[0] if pages else None,
        }
    )


@in_json(POST="view")
def cutout(request: HttpRequest) -> HttpResponse:
    """Answer with a piece without the ground of its photo, made now if it is missing.

    One that is_rough can stand in a row on white. At the top of a story the photo is
    shown in its place, as it is where there is null, because the photo was chosen or
    cannot be read.
    """
    values = read_json(request)
    piece = get_object_or_404(Product, pk=read_number(values, "piece"))
    cut = read_choice(values, "cut", Post.Cut.values)
    found = PieceCutout.objects.filter(product=piece, cut=cut).first()
    if found is None and cut != Post.Cut.PHOTO and may(request, "change"):
        found = cut_piece(product=piece, cut=cut)
    return JsonResponse({"cutout": make_cutout(cutout=found) if found else None})


@in_json(GET="view", POST="change")
def photos(request: HttpRequest) -> HttpResponse:
    """Keep a photo, or list those used before, or with ?piece= those of a piece."""
    if request.method == "POST":
        photo = _keep_photo(request)
        answer = {
            "card": _get_photo_card(photo.pk),
            "stories": list_stories_with_photo(photo=photo),
        }
        return JsonResponse(answer, status=201)
    if "piece" in request.GET:
        piece = get_object_or_404(Product, pk=read_id(request, "piece"))
        images = [
            {"product_image": image.pk, "image": shrink(photo=image), "alt": image.alt}
            for image in ProductImage.objects.filter(product=piece)
        ]
        return JsonResponse({"photos": images})
    page = Paginator(
        PostPhoto.objects.values_list("pk", flat=True), PHOTOS_ON_PAGE
    ).get_page(request.GET.get("page"))
    found = get_story_photos(ids=page)
    cards = make_photo_cards(photos=[found[pk] for pk in page if pk in found])
    following = page.next_page_number() if page.has_next() else None
    return JsonResponse({"photos": cards, "next": following})


@in_json(GET="view", POST="change")
def photo(request: HttpRequest, pk: int) -> HttpResponse:
    """Answer with what is known of a photo, or change it wherever it is shown."""
    found = get_object_or_404(PostPhoto, pk=pk)
    if request.method == "POST":
        describe_photo(photo=found, values=_read_photo(read_json(request)))
    return JsonResponse({"card": _get_photo_card(pk)})


@in_json(POST="change")
def turn(request: HttpRequest, pk: int) -> HttpResponse:
    """Turn a photo by a quarter, clockwise, wherever it is shown."""
    turn_photo(photo=get_object_or_404(PostPhoto, pk=pk))
    return JsonResponse({"card": _get_photo_card(pk)})


def _publish(post: Post, values: Values) -> None:
    publish_story(
        post=post,
        publish_at=read_moment(values, "publish_at"),
        update_note=read_text(values, "update_note", most=NOTE_LETTERS),
        version=read_number(values, "version"),
    )
    check_stories(post=post)


def _undo(post: Post, values: Values) -> None:
    undo_publishing(post=post, **_read_window(values))
    check_stories(post=post)


def _go_offline(post: Post, values: Values) -> None:
    pk = read_optional_id(values, "replaced_by")
    take_offline(
        post=post,
        replaced_by=get_object_or_404(Post, pk=pk) if pk else None,
        **_read_window(values),
    )


def _discard(post: Post, values: Values) -> None:
    discard_changes(post=post, version=read_number(values, "version"))


def _put_back(post: Post, values: Values) -> None:
    old = get_object_or_404(post.versions, pk=read_number(values, "version_id"))
    put_back_version(post=post, old=old, **_read_window(values))


def _set_aside(post: Post, values: Values) -> None:
    set_text_aside(post=post, data=_read_data(values))


def _delete(post: Post, values: Values) -> None:
    delete_story(post=post, version=read_number(values, "version"))


def _undelete(post: Post, values: Values) -> None:
    restore_story(post=post, version=read_number(values, "version"))


def _confirm(post: Post, values: Values) -> None:
    confirm_story(post=post, version=read_number(values, "version"))


ACTIONS: dict[str, Callable[[Post, Values], object]] = {
    "publish": _publish,
    "undo": _undo,
    "offline": _go_offline,
    "discard": _discard,
    "restore": _put_back,
    "aside": _set_aside,
    "delete": _delete,
    "undelete": _undelete,
    "confirm": _confirm,
}


def _answer_state(request: HttpRequest, post: Post) -> JsonResponse:
    return JsonResponse({**get_state(post=post), "csrf": get_token(request)})


def _read_window(values: Values) -> dict[str, Any]:
    """Return which version of a story a window shows, and the name of the window."""
    return {
        "version": read_number(values, "version"),
        "window": read_text(values, "window", least=1, most=WINDOW_LETTERS),
    }


def _read_data(values: Values) -> Values:
    data = values.get("data")
    if not isinstance(data, dict):
        raise BadRequestError("data is not the working copy of a story.")
    return data


def _keep_photo(request: HttpRequest) -> PostPhoto:
    """Keep the photo that was sent, or a copy of the named photo of a piece."""
    file = request.FILES.get("image")
    if file is not None:
        return keep_photo(file=file, name=file.name or "The photo")
    if request.content_type == "application/json":
        pk = read_number(read_json(request), "product_image")
    else:
        text = request.POST.get("product_image", "")
        if not text.isdecimal():
            raise BadRequestError("There is neither image nor product_image.")
        pk = int(text)
    image = get_object_or_404(ProductImage.objects.select_related("product"), pk=pk)
    return _keep_piece_photo(image)


def _keep_piece_photo(image: ProductImage) -> PostPhoto:
    """Keep a photo of a piece for the stories, with what the shop knows of it."""
    known = {
        "origin": PostPhoto.Origin.SUPPLIER,
        "product": image.product,
        "alt": image.alt,
    }
    name = image.product.name
    try:
        with image.image.open("rb") as file:
            photo = keep_photo(file=file, name=name, **known)
    except OSError as error:
        raise UnreadablePhotoError(name=name) from error
    missing = {
        field: value for field, value in known.items() if not getattr(photo, field)
    }
    return describe_photo(photo=photo, values=missing) if missing else photo


def _get_photo_card(pk: int) -> Card:
    return make_photo_cards(photos=get_story_photos(ids=[pk]).values())[0]


def _read_photo(values: Values) -> Values:
    """Return the fields of a photo that change, in the types that they have."""
    known = {*PHOTO_TEXTS, "product", "licence_read_on", "is_changed"}
    unknown = set(values) - known - {"focus_x", "focus_y"}
    if unknown:
        raise BadRequestError(f"{min(unknown)} is not a field of a photo.")
    read: dict[str, Callable[[Values, str], Any]] = {
        "product": _read_piece,
        "licence_read_on": read_day,
        "is_changed": read_flag,
        "focus_x": read_number,
        "focus_y": read_number,
    }
    return {name: read.get(name, _read_photo_text)(values, name) for name in values}


def _read_photo_text(values: Values, name: str) -> str:
    return read_text(values, name, most=FIELD_LETTERS)


def _read_piece(values: Values, name: str) -> Product | None:
    pk = read_optional_id(values, name)
    return get_object_or_404(Product, pk=pk) if pk else None
