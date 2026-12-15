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
from transfer.services import (
    FEED_MAX_BYTES,
    PHOTO_MAX_BYTES,
    apply_item_bundle,
    queue_feed_import,
    store_photo,
)

logger = logging.getLogger(__name__)
CHUNK_BYTES = 64 * 1024


def token_required(view: Callable[..., JsonResponse]) -> Callable[..., JsonResponse]:
    """Let a request through only when it carries settings.TRANSFER_TOKEN.

    The wrapped view answers 404 while no token is set, 400 over plain HTTP
    outside DEBUG and 401 for a missing or wrong token. It is exempt from CSRF,
    because it is never called with a session.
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
    """Apply one pushed item bundle; ?force replaces copy changed on this side.

    Returns:
        200 with the result, whether it was complete, notes and the digest of this
        side's copy; 400 for a body that is not JSON; 404 for an item this side
        does not have; 409 with the photo names to send first; 422 for a bundle
        that breaks a rule.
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
@require_http_methods(["PUT"])
def photo(request: HttpRequest, name: str) -> JsonResponse:
    """Store one product photo file, sent as the raw body, under name.

    Returns:
        201 when the file was written and 200 when storage already had it; 400
        without a Content-Length up to PHOTO_MAX_BYTES or when the body stops
        short of it; 422 for a name or content that is refused.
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
    """Take a feed file, sent as the raw body, and queue its import.

    Returns:
        202 once the import is queued; 404 for a feed this side does not have;
        400 without a Content-Length up to FEED_MAX_BYTES or when the body stops
        short of it; 409 while an import of the feed is running.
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
    """Return the raw body read from the stream, past Django's own size limit.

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
    """Return a business error as its code and message."""
    return _error(
        status, getattr(exc, "code", None) or "invalid", " ".join(exc.messages)
    )


def _error(status: int, code: str, message: str) -> JsonResponse:
    """Return an error answer the sending side can read."""
    return JsonResponse({"error": code, "message": message}, status=status)
