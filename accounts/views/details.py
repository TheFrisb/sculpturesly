from typing import Any

from django.contrib.auth import logout, update_session_auth_hash
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils.functional import SimpleLazyObject
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from accounts.exceptions import EmailTakenError, EmailUnchangedError, WrongPasswordError
from accounts.forms import (
    CurrentPasswordForm,
    EmailChangeForm,
    NameForm,
    PasswordChangeForm,
)
from accounts.models import EmailConfirmation
from accounts.services import change_password, delete_account, request_email_change
from accounts.views.base import account_context, account_required, list_saved_addresses
from common.htmx import redirect_page, render_page, wants_fragment

DELETE_FAILED = "We couldn't delete your account. Write to us and we'll do it for you."


@require_GET
@account_required
def details(request: HttpRequest) -> HttpResponse:
    """Render the addresses and details page."""
    return render_details(request)


@require_POST
@account_required
def details_name(request: HttpRequest) -> HttpResponse:
    """Save the posted first and last name, and render their row again."""
    form = NameForm(request.POST, instance=request.user)
    is_saved = form.is_valid()
    if is_saved:
        form.save()
    return _answer_row(request, row="name", is_saved=is_saved, name_form=form)


@sensitive_post_parameters("current_password")
@require_POST
@account_required
def details_email(request: HttpRequest) -> HttpResponse:
    """Send a confirmation link to the posted new email address, and render its row.

    The address changes once the link is opened; until then the row shows the new
    one as waiting.
    """
    form = EmailChangeForm(request.POST)
    is_saved = False
    if form.is_valid():
        try:
            request_email_change(
                user=request.user,
                email=form.cleaned_data["email"],
                current_password=form.cleaned_data["current_password"],
            )
        except WrongPasswordError as exc:
            form.add_error("current_password", exc)
        except (EmailTakenError, EmailUnchangedError) as exc:
            form.add_error("email", exc)
        else:
            is_saved = True
    return _answer_row(
        request, row="email", is_saved=is_saved, email_form=None if is_saved else form
    )


@sensitive_post_parameters("current_password", "new_password")
@require_POST
@account_required
def details_password(request: HttpRequest) -> HttpResponse:
    """Replace the password with the posted one, and render its row again.

    The visitor stays signed in here; their other sessions end.
    """
    form = PasswordChangeForm(request.POST)
    is_saved = False
    if form.is_valid():
        try:
            user = change_password(
                user=request.user,
                current_password=form.cleaned_data["current_password"],
                new_password=form.cleaned_data["new_password"],
            )
        except WrongPasswordError as exc:
            form.add_error("current_password", exc)
        except ValidationError as exc:
            form.add_error("new_password", exc)
        else:
            update_session_auth_hash(request, user)
            is_saved = True
    return _answer_row(
        request,
        row="password",
        is_saved=is_saved,
        password_form=None if is_saved else form,
    )


@sensitive_post_parameters("current_password")
@require_POST
@account_required
def account_delete(request: HttpRequest) -> HttpResponse:
    """Delete the signed-in account once its password is confirmed, and sign out.

    Past orders stay, without an owner.
    """
    form = CurrentPasswordForm(request.POST)
    notice = ""
    if form.is_valid():
        try:
            delete_account(
                user=request.user,
                current_password=form.cleaned_data["current_password"],
            )
        except WrongPasswordError as exc:
            form.add_error("current_password", exc)
        except ProtectedError:
            notice = DELETE_FAILED
        else:
            logout(request)
            return redirect_page(request, "shop:home")
    return render_details(request, row="delete", delete_form=form, delete_notice=notice)


def render_details(
    request: HttpRequest,
    *,
    row: str = "addresses",
    saved: str = "",
    name_form: NameForm | None = None,
    email_form: EmailChangeForm | None = None,
    password_form: PasswordChangeForm | None = None,
    delete_form: CurrentPasswordForm | None = None,
    delete_notice: str = "",
) -> HttpResponse:
    """Render the addresses and details page, or the row htmx asked for.

    Args:
        request: The current request, from a signed-in visitor.
        row: Partial to render for htmx: name, email, password, addresses or
            delete.
        saved: Row whose change was saved, to confirm it.
        name_form: Posted name form to show again; None for the saved name.
        email_form: Posted email form to show again; None for the current email.
        password_form: Posted password form to show again; None for an empty one.
        delete_form: Posted delete form to show again; None for an empty one.
        delete_notice: Why the account could not be deleted.
    """
    user = request.user
    context = {
        **account_context(request, section="details"),
        "name_form": name_form or NameForm(instance=user),
        "email_form": email_form or EmailChangeForm(initial={"email": user.email}),
        "password_form": password_form or PasswordChangeForm(),
        "delete_form": delete_form or CurrentPasswordForm(),
        "delete_notice": delete_notice,
        "saved": saved,
        "pending_email": SimpleLazyObject(
            lambda: (
                EmailConfirmation.objects.filter(user=user)
                .exclude(email=user.email)
                .values_list("email", flat=True)
                .first()
            )
        ),
        "addresses": SimpleLazyObject(lambda: list(list_saved_addresses(user=user))),
    }
    return render_page(request, "accounts/pages/details.html", context, partial=row)


def _answer_row(
    request: HttpRequest, *, row: str, is_saved: bool, **forms: Any
) -> HttpResponse:
    """Answer a posted details row: its partial for htmx, else the page.

    A saved row is swapped whole, so typed passwords leave the page; a plain form
    post that saved goes back to the page.
    """
    if is_saved and not wants_fragment(request):
        return redirect("accounts:details")
    response = render_details(request, row=row, saved=row if is_saved else "", **forms)
    if is_saved:
        response["HX-Reswap"] = "innerHTML"
    return response
