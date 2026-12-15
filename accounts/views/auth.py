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
)
from accounts.forms import CreateAccountForm, EmailForm, PasswordForm, SignInForm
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


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
@human_required
def sign_in(request: HttpRequest) -> HttpResponse:
    """Render the sign-in page, and sign in the visitor whose details it posts.

    ?next= names the page to go to afterwards; one on another site is ignored. A
    visitor who is signed in already goes straight there. A visitor whose email is
    not confirmed yet is offered the confirmation link again.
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
    """Sign the visitor out and go to the home page."""
    logout(request)
    return redirect("shop:home")


@never_cache
@sensitive_post_parameters("password")
@require_http_methods(["GET", "POST"])
@human_required
def create_account(request: HttpRequest) -> HttpResponse:
    """Render the create-account page, and open the account it posts.

    The account can be used once its email is confirmed: the page then says where
    the link went and offers to send it again. An address that already has an
    account gets the same page, and its owner an email saying so, so the page
    never tells a stranger whose address has an account.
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
    """Render the forgot-password page, and email a reset link to the posted address.

    The page answers the same whether or not an account has the address, so it
    does not tell who has one.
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
    """Render the page a password reset link opens, and save the password it posts.

    The visitor is signed in once the password is saved. A link that is malformed,
    used already or older than PASSWORD_RESET_TIMEOUT shows the expired state.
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
@require_http_methods(["GET", "POST"])
def email_verify(request: HttpRequest, token: str) -> HttpResponse:
    """Ask to confirm the address a confirmation link was sent to, and confirm it.

    The question is a GET and the confirmation a POST, because mail scanners open
    the links in an email and must not confirm an address for anyone. The account
    then holds the orders placed as a guest with that address. An expired link
    offers a new one; a used or unknown link, or an address another account took
    meanwhile, says why it cannot be confirmed.
    """
    if request.method == "GET":
        return render(request, "accounts/pages/email_verify.html", {"ask": True})
    context: dict[str, Any] = {}
    try:
        user = confirm_email(token=token)
    except EmailConfirmationExpiredError as exc:
        context["expired_email"] = (exc.params or {}).get("email", "")
    except BusinessError as exc:
        context["problem"] = exc.messages[0]
    else:
        claim_guest_orders(user=user)
        context["confirmed"] = user
    return render(request, "accounts/pages/email_verify.html", context)


@require_POST
@human_required
def email_resend(request: HttpRequest) -> HttpResponse:
    """Email a fresh confirmation link to the posted address, if one is awaited.

    The answer is the same either way, so it does not tell which addresses have an
    account. htmx gets a short status; a plain form post goes to the sign-in page.
    """
    form = EmailForm(request.POST)
    if form.is_valid():
        resend_email_confirmation(email=form.cleaned_data["email"])
    if not wants_fragment(request):
        return redirect("accounts:sign-in")
    return render(request, "accounts/partials/resend.html#sent")


def _sign_in(request: HttpRequest, *, user: User) -> None:
    """Sign the user in, bring their guest cart along and claim their guest orders."""
    login(request, user)
    merge_guest_cart(request)
    claim_guest_orders(user=user)


def _next_url(request: HttpRequest) -> str:
    """Return where to go after signing in: ?next= when it is on this site."""
    url = request.POST.get("next") or request.GET.get("next", "")
    if url.startswith("/") and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return iri_to_uri(url)
    return reverse("accounts:orders")
