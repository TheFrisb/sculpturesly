import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings

TIMEOUT_SECONDS = 120
USER_AGENT = "shop-transfer/1.0"


class RemoteError(Exception):
    """The other installation refused a request or could not be reached.

    status is the HTTP status, 0 when no answer came. code and data are the
    error code and the whole answer the other side gave.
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
    """Redirect handler that follows nothing, so the token is never sent on."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = build_opener(_NoRedirects)


def send_item(
    *, bundle: dict[str, Any], base: str = "", force: bool = False
) -> dict[str, Any]:
    """Send one item bundle to the installation at settings.TRANSFER_REMOTE_URL.

    Args:
        bundle: Data from get_item_bundle.
        base: Digest of the other side's copy this one started from, which the
            other side then holds its copy to; empty when it is not known.
        force: Replace copy and photos that were changed on the other side.

    Returns:
        The other side's answer: result, complete, notes and digest.

    Raises:
        RemoteError: when the other side refuses or cannot be reached; code is
            missing_photos, with the names under data["missing"], when photo
            files have to be sent first.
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
        name: Storage name of the photo, kept on the other side.
        content: The whole file.

    Raises:
        RemoteError: when the other side refuses or cannot be reached.
    """
    _send(
        method="PUT",
        path=f"transfer/photos/{name}",
        body=content,
        content_type="application/octet-stream",
    )


def send_feed(*, slug: str, content: bytes, force: bool = False) -> None:
    """Send a feed file to the other installation, which queues its import.

    Args:
        slug: Slug of the feed, the same on both sides.
        content: The whole feed file.
        force: Passed to the other side's import.

    Raises:
        RemoteError: when the other side refuses or cannot be reached.
    """
    _send(
        method="PUT",
        path=f"transfer/feeds/{slug}/",
        body=content,
        content_type="application/xml",
        force=force,
    )


def _send(
    *, method: str, path: str, body: bytes, content_type: str, force: bool = False
) -> dict[str, Any]:
    """Send an authenticated request and return the JSON answer.

    Raises:
        RemoteError: for an answer of 300 or above, no answer, or no settings.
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
            "Content-Type": content_type,
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read() or b"{}")
    except HTTPError as exc:
        data = _answer(exc.read())
        raise RemoteError(
            status=exc.code,
            code=data.get("error", "http_error"),
            message=data.get("message") or f"{exc.code} {exc.reason}",
            data=data,
        ) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RemoteError(status=0, code="unreachable", message=str(exc)) from exc


def _answer(body: bytes) -> dict[str, Any]:
    """Return an error body as data, or nothing when it is not a JSON object."""
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
