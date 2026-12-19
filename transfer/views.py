import json
import logging
import secrets
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import Http404, HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from suppliers.models import SupplierFeed
from transfer.exceptions import (
    FeedImportRunningError,
    InvalidPhotoError,
    MissingPhotosError,
    UnknownItemError,
)
from transfer.selectors import get_highlights_bundle
from transfer.services import (
    FEED_MAX_BYTES,
    PHOTO_MAX_BYTES,
    apply_item_bundle,
    queue_feed_import,
    queue_highlights,
    store_photo,
)

logger = logging.getLogger(__name__)
CHUNK_BYTES = 64 * 1024


def token_required(view: Callable[..., JsonResponse]) -> Callable[..., JsonResponse]:
    """Require settings.TRANSFER_TOKEN as a bearer token.

    The wrapped view responds 404 while no token is configured, 400 over plain HTTP
    outside DEBUG and 401 for a missing or wrong token. It is CSRF-exempt because it
    does not use session authentication.
    """

    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> JsonResponse:
        if not settings.TRANSFER_TOKEN:
            raise Http404
        if not settings.DEBUG and not request.is_secure():
            return _error(400, "https_required", "Use HTTPS.")
        expected = f"Bearer {settings.TRANSFER_TOKEN}".encode()
        given = request.headers.get("Authorization", "").encode()
        if not secrets.compare_digest(given, expected):
            logger.warning(
                "Transfer request refused from %s",
                request.headers.get("X-Forwarded-For")
                or request.META.get("REMOTE_ADDR"),
            )
            return _error(401, "unauthorized", "The token is missing or wrong.")
        return view(request, *args, **kwargs)

    return csrf_exempt(wrapped)


@token_required
@require_POST
def item(request: HttpRequest) -> JsonResponse:
    """Apply one pushed item bundle; ?force overwrites copy changed locally.

    Returns:
        200 with the result, complete, notes and digest; 400 for invalid JSON; 404 for
        an unknown item; 409 with the names of photos to send first; 422 for a
        bundle that breaks a rule or conflicts with another row.
    """
    try:
        bundle = json.loads(request.body)
    except ValueError:
        return _error(400, "invalid_json", "The body is not JSON.")
    try:
        applied = apply_item_bundle(bundle=bundle, force="force" in request.GET)
    except UnknownItemError as exc:
        return _refusal(404, exc)
    except MissingPhotosError as exc:
        return JsonResponse({"error": exc.code, "missing": exc.names}, status=409)
    except ValidationError as exc:
        return _refusal(422, exc)
    except IntegrityError as exc:
        return _error(422, "conflict", str(exc).splitlines()[0])
    return JsonResponse(
        {
            "result": applied.result,
            "complete": applied.complete,
            "notes": applied.notes,
            "digest": applied.digest,
        }
    )


@token_required
@require_http_methods(["GET", "POST"])
def highlights(request: HttpRequest) -> JsonResponse:
    """Return this side's highlights bundle, or queue a pushed one to replace it.

    Returns:
        For GET, 200 with the bundle. For POST, 202 once the bundle is queued and
        200 when this side already matches, each with queued, notes and planned,
        the rows as this side will hold them; 400 for invalid JSON; 409 with the
        names of photos to send first; 422 for a bundle that cannot be read.
    """
    if request.method == "GET":
        return JsonResponse(get_highlights_bundle())
    try:
        bundle = json.loads(request.body)
    except ValueError:
        return _error(400, "invalid_json", "The body is not JSON.")
    try:
        planned = queue_highlights(bundle=bundle)
    except MissingPhotosError as exc:
        return JsonResponse({"error": exc.code, "missing": exc.names}, status=409)
    except ValidationError as exc:
        return _refusal(422, exc)
    queued = bool(planned.differences)
    return JsonResponse(
        {"queued": queued, "notes": planned.notes, "planned": planned.bundle},
        status=202 if queued else 200,
    )


@token_required
@require_http_methods(["PUT"])
def photo(request: HttpRequest, name: str) -> JsonResponse:
    """Store one photo of a product or of a highlighted row, sent as the raw body.

    Returns:
        201 when the file was written; 200 when it already existed; 400 unless
        Content-Length is 1 to PHOTO_MAX_BYTES and matched by the body; 422 for a
        refused name or content.
    """
    content = _body(request, limit=PHOTO_MAX_BYTES)
    if content is None:
        return _error(400, "invalid_length", "The body has no usable length.")
    try:
        stored = store_photo(name=name, content=content)
    except InvalidPhotoError as exc:
        return _refusal(422, exc)
    return JsonResponse({"stored": stored}, status=201 if stored else 200)


@token_required
@require_http_methods(["PUT"])
def feed(request: HttpRequest, slug: str) -> JsonResponse:
    """Store a feed file, sent as the raw body, and queue its import.

    ?force allows deactivating a large share of the feed's items.

    Returns:
        202 once the import is queued; 404 for an unknown feed; 400 unless
        Content-Length is 1 to FEED_MAX_BYTES and matched by the body; 409 while an
        import of the feed is in progress.
    """
    supplier_feed = SupplierFeed.objects.filter(slug=slug).first()
    if supplier_feed is None:
        return _error(404, "unknown_feed", f"No feed {slug} here.")
    content = _body(request, limit=FEED_MAX_BYTES)
    if content is None:
        return _error(400, "invalid_length", "The body has no usable length.")
    try:
        queue_feed_import(
            feed=supplier_feed, content=content, force="force" in request.GET
        )
    except FeedImportRunningError as exc:
        return _refusal(409, exc)
    return JsonResponse({"queued": True}, status=202)


def _body(request: HttpRequest, *, limit: int) -> bytes | None:
    """Return the raw body read from the stream, bypassing Django's size limit.

    Returns:
        None unless Content-Length is between 1 and limit and that many bytes
        arrive.
    """
    length = request.headers.get("Content-Length", "")
    if not length.isdigit() or not 0 < int(length) <= limit:
        return None
    chunks = []
    remaining = int(length)
    while remaining:
        chunk = request.read(min(remaining, CHUNK_BYTES))
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _refusal(status: int, exc: ValidationError) -> JsonResponse:
    """Return a business error's code and message as a JSON error response."""
    return _error(
        status, getattr(exc, "code", None) or "invalid", " ".join(exc.messages)
    )


def _error(status: int, code: str, message: str) -> JsonResponse:
    """Return a JSON error response with a code and message."""
    return JsonResponse({"error": code, "message": message}, status=status)
