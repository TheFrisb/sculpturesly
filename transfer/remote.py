import json
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings

TIMEOUT_SECONDS = 120
USER_AGENT = "shop-transfer/1.0"


class RemoteError(Exception):
    """Request refused by the other installation, or a failure to reach it.

    status is the HTTP status, or 0 without a response. code is the error code and
    data the decoded JSON body.
    """

    def __init__(
        self,
        *,
        status: int,
        code: str,
        message: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.data = data or {}


class _NoRedirects(HTTPRedirectHandler):
    """Redirect handler that follows none, so the token is never forwarded."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = build_opener(_NoRedirects)


def send_item(
    *, bundle: dict[str, Any], base: str = "", force: bool = False
) -> dict[str, Any]:
    """Send one item bundle to the installation at settings.TRANSFER_REMOTE_URL.

    Args:
        bundle: Data from get_item_bundle.
        base: Digest of the remote copy this one is based on, used by the remote side
            to detect its own changes; empty when unknown.
        force: Overwrite copy and photos changed on the remote side.

    Returns:
        The decoded response: result, complete, notes and digest.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
            code is missing_photos, with the names under data["missing"], when photo
            files must be sent first.
    """
    return _send(
        method="POST",
        path="transfer/items/",
        body=json.dumps(bundle | {"base": base} if base else bundle).encode(),
        content_type="application/json",
        force=force,
    )


def send_photo(*, name: str, content: bytes) -> None:
    """Send one product photo file to the other installation.

    Args:
        name: Storage name of the photo, identical on both sides.
        content: The whole file.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
    """
    _send(
        method="PUT",
        path=f"transfer/photos/{name}",
        body=content,
        content_type="application/octet-stream",
    )


def fetch_highlights() -> dict[str, Any]:
    """Return the other installation's highlights bundle.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
    """
    return _send(method="GET", path="transfer/highlights/")


def send_highlights(*, bundle: dict[str, Any]) -> dict[str, Any]:
    """Send the highlights bundle to the other installation, which queues it.

    Args:
        bundle: Data from get_highlights_bundle.

    Returns:
        The decoded response: queued, notes and planned.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
            code is missing_photos, with the names under data["missing"], when photo
            files must be sent first.
    """
    return _send(
        method="POST",
        path="transfer/highlights/",
        body=json.dumps(bundle).encode(),
        content_type="application/json",
    )


def send_feed(*, slug: str, content: bytes, force: bool = False) -> None:
    """Send a feed file to the other installation, which queues its import.

    Args:
        slug: Slug of the feed, identical on both sides.
        content: The whole feed file.
        force: Passed to the remote import.

    Raises:
        RemoteError: when the request is refused or the remote side is unreachable.
    """
    _send(
        method="PUT",
        path=f"transfer/feeds/{slug}/",
        body=content,
        content_type="application/xml",
        force=force,
    )


def _send(
    *,
    method: str,
    path: str,
    body: bytes | None = None,
    content_type: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Send an authenticated request and return the decoded JSON response.

    Raises:
        RemoteError: for a status of 300 or above, no response, a body that is not a
            JSON object or missing settings.
    """
    if not settings.TRANSFER_REMOTE_URL or not settings.TRANSFER_REMOTE_TOKEN:
        raise RemoteError(
            status=0,
            code="not_configured",
            message="Set TRANSFER_REMOTE_URL and TRANSFER_REMOTE_TOKEN in .env.",
        )
    url = f"{settings.TRANSFER_REMOTE_URL}/{quote(path)}"
    request = Request(
        url + ("?force=1" if force else ""),
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {settings.TRANSFER_REMOTE_TOKEN}",
            "User-Agent": USER_AGENT,
        }
        | ({"Content-Type": content_type} if content_type else {}),
    )
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            status, body = response.status, response.read()
    except HTTPError as exc:
        data = _answer(exc.read())
        raise RemoteError(
            status=exc.code,
            code=data.get("error", "http_error"),
            message=data.get("message") or f"{exc.code} {exc.reason}",
            data=data,
        ) from exc
    except (OSError, HTTPException) as exc:
        raise RemoteError(status=0, code="unreachable", message=str(exc)) from exc
    try:
        answer = json.loads(body or b"{}")
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise RemoteError(
            status=status,
            code="bad_response",
            message=f"{status} with a body that is not a JSON object",
        )
    return answer


def _answer(body: bytes) -> dict[str, Any]:
    """Return an error body as a dict, empty when it is not a JSON object."""
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
