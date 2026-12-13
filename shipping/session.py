from django.http import HttpRequest

from common.countries import COUNTRIES

SESSION_KEY = "delivery_country"


def get_visitor_country(request: HttpRequest) -> str:
    """Return the country the visitor most likely wants delivery to.

    The country chosen at checkout comes first, then the one Cloudflare locates
    the visitor in, then the region of the browser's first language that names
    one of our countries.

    Args:
        request: Request with the session middleware applied.

    Returns:
        A two-letter code from COUNTRIES, or "" when none is known.
    """
    session = getattr(request, "session", None)
    remembered = session.get(SESSION_KEY, "") if session is not None else ""
    if remembered in COUNTRIES:
        return remembered
    located = request.headers.get("CF-IPCountry", "").upper()
    if located in COUNTRIES:
        return located
    return _language_country(request.headers.get("Accept-Language", ""))


def remember_visitor_country(request: HttpRequest, country: str) -> None:
    """Keep the country a visitor chose at checkout for the next quotes.

    Args:
        request: Request with the session middleware applied.
        country: Two-letter code; one not in COUNTRIES is ignored.
    """
    if country in COUNTRIES and request.session.get(SESSION_KEY) != country:
        request.session[SESSION_KEY] = country


def _language_country(header: str) -> str:
    """Read a country from the first language: de-AT gives AT, a bare de gives DE."""
    tag = header.split(",")[0].split(";")[0].strip()
    parts = tag.replace("_", "-").split("-")
    for code in (parts[1] if len(parts) > 1 else "", parts[0]):
        if len(code) == 2 and code.upper() in COUNTRIES:
            return code.upper()
    return ""
