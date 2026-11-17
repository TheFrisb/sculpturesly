from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

EXPIRED_TOKEN = "expired"


def sign_in(request: HttpRequest) -> HttpResponse:
    """Render the sign-in page design.

    Used while the design is worked out: validation and the failed sign-in notice
    run in the browser.
    """
    return render(request, "accounts/pages/sign_in.html")


def create_account(request: HttpRequest) -> HttpResponse:
    """Render the create-account page design.

    Used while the design is worked out: validation and the check-your-email step
    run in the browser.
    """
    return render(request, "accounts/pages/create_account.html")


def password_forgot(request: HttpRequest) -> HttpResponse:
    """Render the forgot-password page design.

    Used while the design is worked out: validation and the link-sent step run in
    the browser.
    """
    return render(request, "accounts/pages/password_forgot.html")


def password_reset(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    """Render the reset-password page design, or its expired-link state.

    Used while the design is worked out: nothing is checked, and the token
    "expired" shows the expired state.
    """
    return render(
        request,
        "accounts/pages/password_reset.html",
        {"expired": token == EXPIRED_TOKEN},
    )


def email_verify(request: HttpRequest, token: str) -> HttpResponse:
    """Render the email-confirmed page design, or its expired-link state.

    Used while the design is worked out: nothing is checked, and the token
    "expired" shows the expired state.
    """
    return render(
        request,
        "accounts/pages/email_verify.html",
        {"expired": token == EXPIRED_TOKEN},
    )
