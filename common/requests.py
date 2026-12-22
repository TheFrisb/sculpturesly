from ipaddress import ip_address

from django.http import HttpRequest

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100


def read_query(request: HttpRequest) -> str:
    """Return ?q= with whitespace collapsed, truncated to MAX_QUERY_LENGTH."""
    return " ".join(request.GET.get("q", "").split())[:MAX_QUERY_LENGTH]


def read_page(request: HttpRequest, *, last: int) -> int:
    """Return ?page= clamped to 1 through last; 1 when malformed."""
    try:
        return min(max(int(request.GET.get("page", 1)), 1), last)
    except ValueError:
        return 1


def read_id(request: HttpRequest, name: str) -> int | None:
    """Return the query parameter name as an integer; None when missing or malformed."""
    try:
        return int(request.GET[name])
    except (KeyError, ValueError):
        return None


def read_ip(request: HttpRequest) -> str:
    """Return the visitor's IP address, as the proxy names it, or "" when malformed."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    try:
        return str(ip_address(forwarded or request.META.get("REMOTE_ADDR", "")))
    except ValueError:
        return ""
