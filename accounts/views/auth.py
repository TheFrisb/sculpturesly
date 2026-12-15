from typing import Any

from django.contrib.auth import login, logout
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.encoding import iri_to_uri
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.exceptions import (
    EmailConfirmationExpiredError,
    EmailNotVerifiedError,
    EmailTakenError,
    InvalidCredentialsError,
    PasswordResetLinkInvalidError,
    WrongPasswordError,
)
from accounts.forms import (
    CreateAccountForm,
    CurrentPasswordForm,
    EmailForm,
    PasswordForm,
    SignInForm,
)
from accounts.models import User
from accounts.services import (
    authenticate_user,
    confirm_email,
    get_password_reset_user,
    register_user,
    remind_account_owner,
    request_password_reset,
    resend_email_confirmation,
    reset_password,
)
from analytics.conversions import Conversion
from analytics.events import Event, track
from analytics.pixels import track_conversion
from cart.session import merge_guest_cart
from common.emails import normalize_email
from common.exceptions import BusinessError
from common.htmx import redirect_page, render_page, wants_fragment
from common.turnstile import human_required
from orders.services import claim_guest_orders

WRONG_PASSWORD = "That isn't this account's password."


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
@human_required
def sign_in(request: HttpRequest) -> HttpResponse:
    """Render the sign-in page and sign the visitor in on POST.

    Redirects to ?next=, ignoring URLs on another host; a signed-in visitor is
    redirected immediately. An unconfirmed account is offered a new confirmation
    email.
    """
    next_url = _next_url(request)
    if request.user.is_authenticated:
        return redirect_page(request, next_url)
    form = SignInForm(request.POST or None)
    notice = unconfirmed = ""
    if form.is_valid():
        try:
            user = authenticate_user(
                identifier=form.cleaned_data["email"],
                password=form.cleaned_data["password"],
            )
        except EmailNotVerifiedError as exc:
            notice = exc.messages[0]
            unconfirmed = (exc.params or {}).get("email", "")
        except InvalidCredentialsError as exc:
            notice = exc.messages[0]
        else:
            _sign_in(request, user=user)
            return redirect_page(request, next_url)
    context = {
        "form": form,
        "next_url": next_url,
        "notice": notice,
        "unconfirmed": unconfirmed,
    }
    return render_page(request, "accounts/pages/sign_in.html", context, partial="flow")


@require_POST
def sign_out(request: HttpRequest) -> HttpResponse:
    """Sign the visitor out and redirect to the home page."""
    logout(request)
    return redirect("shop:home")


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
@human_required
def create_account(request: HttpRequest) -> HttpResponse:
    """Render the create-account page and register an account on POST.

    The account is usable once its email is confirmed. A taken address gets the same
    response and its owner is emailed instead, which prevents account enumeration.
    """
    if request.user.is_authenticated:
        return redirect_page(request, "accounts:orders")
    form = CreateAccountForm(request.POST or None)
    sent_to = ""
    if form.is_valid():
        try:
            user = register_user(**form.cleaned_data)
        except EmailTakenError:
            remind_account_owner(email=form.cleaned_data["email"])
            sent_to = normalize_email(form.cleaned_data["email"])
        except ValidationError as exc:
            form.add_error("password", exc)
        else:
            sent_to = user.email
    context = {"form": form, "sent_to": sent_to}
    response = render_page(
        request, "accounts/pages/create_account.html", context, partial="flow"
    )
    if sent_to:
        track(response, Event.ACCOUNT_CREATED)
        track_conversion(
            request, response, Conversion.COMPLETE_REGISTRATION, email=sent_to
        )
    return response


@never_cache
@require_http_methods(["GET", "POST"])
@human_required
def password_forgot(request: HttpRequest) -> HttpResponse:
    """Render the forgot-password page and email a reset link on POST.

    The response is the same whether or not an account has the address, which
    prevents account enumeration.
    """
    form = EmailForm(request.POST or None)
    sent_to = ""
    if form.is_valid():
        sent_to = form.cleaned_data["email"]
        request_password_reset(email=sent_to)
    context = {"form": form, "sent_to": sent_to}
    return render_page(
        request, "accounts/pages/password_forgot.html", context, partial="flow"
    )


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
def password_reset(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    """Render the page of a password reset link and save the new password on POST.

    Signs the user in once the password is saved. A link that is malformed, used or
    older than PASSWORD_RESET_TIMEOUT renders the expired state.
    """
    form = PasswordForm(request.POST or None)
    is_expired = is_done = False
    try:
        get_password_reset_user(uidb64=uidb64, token=token)
        if form.is_valid():
            user = reset_password(
                uidb64=uidb64, token=token, password=form.cleaned_data["password"]
            )
            _sign_in(request, user=user)
            is_done = True
    except PasswordResetLinkInvalidError:
        is_expired = True
    except ValidationError as exc:
        form.add_error("password", exc)
    context = {"form": form, "is_expired": is_expired, "is_done": is_done}
    return render_page(
        request, "accounts/pages/password_reset.html", context, partial="flow"
    )


@never_cache
@sensitive_post_parameters("current_password")
@require_http_methods(["GET", "POST"])
@human_required
def email_verify(request: HttpRequest, token: str) -> HttpResponse:
    """Render the page of an email confirmation link and confirm the address on POST.

    GET changes nothing, because mail scanners open links. The POST carries the
    account's password, so it also signs the visitor in, which claims the guest orders
    placed with the address. An expired link offers a new one; any other failure renders
    its reason.
    """
    form = CurrentPasswordForm(request.POST or None)
    context: dict[str, Any] = {"form": form}
    if form.is_valid():
        try:
            user = confirm_email(
                token=token, password=form.cleaned_data["current_password"]
            )
        except WrongPasswordError:
            form.add_error("current_password", WRONG_PASSWORD)
        except EmailConfirmationExpiredError as exc:
            context["expired_email"] = (exc.params or {}).get("email", "")
        except BusinessError as exc:
            context["problem"] = exc.messages[0]
        else:
            _sign_in(request, user=user)
            context["confirmed"] = user
    return render_page(
        request, "accounts/pages/email_verify.html", context, partial="flow"
    )


@require_POST
@human_required
def email_resend(request: HttpRequest) -> HttpResponse:
    """Email the confirmation link to the posted address if it awaits confirmation.

    The response is the same either way, which prevents account enumeration. Returns
    a status fragment to htmx and redirects a plain post to the sign-in page.
    """
    form = EmailForm(request.POST)
    if form.is_valid():
        resend_email_confirmation(email=form.cleaned_data["email"])
    if not wants_fragment(request):
        return redirect("accounts:sign-in")
    return render(request, "accounts/partials/resend.html#sent")


def _sign_in(request: HttpRequest, *, user: User) -> None:
    """Sign the user in, merge their guest cart and claim their guest orders."""
    login(request, user)
    merge_guest_cart(request)
    claim_guest_orders(user=user)


def _next_url(request: HttpRequest) -> str:
    """Return the posted or queried next URL if on this site, else the orders page."""
    url = request.POST.get("next") or request.GET.get("next", "")
    if url.startswith("/") and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return iri_to_uri(url)
    return reverse("accounts:orders")
