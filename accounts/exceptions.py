from common.exceptions import BusinessError


class InvalidCredentialsError(BusinessError):
    """No active account matches the sign-in name and password."""

    code = "invalid_credentials"
    message = "That email and password don't match."


class EmailNotVerifiedError(BusinessError):
    """The account's email is not confirmed yet; params carry email."""

    code = "email_not_verified"
    message = "Confirm %(email)s with the link we sent before signing in."


class EmailTakenError(BusinessError):
    """Another account already uses the email address."""

    code = "email_taken"
    message = "An account with this email address already exists."


class EmailUnchangedError(BusinessError):
    """The new email address is the one the account already has."""

    code = "email_unchanged"
    message = "This is already your email address."


class WrongPasswordError(BusinessError):
    """The current password given to authorize a change is wrong."""

    code = "wrong_password"
    message = "Your current password is not correct."


class EmailConfirmationInvalidError(BusinessError):
    """No pending email confirmation has the link's token."""

    code = "email_confirmation_invalid"
    message = "This confirmation link is not valid."


class EmailConfirmationExpiredError(BusinessError):
    """The confirmation link is past its expiry; params carry email."""

    code = "email_confirmation_expired"
    message = "This confirmation link has expired."


class PasswordResetLinkInvalidError(BusinessError):
    """The password reset link is malformed, expired or already used."""

    code = "password_reset_link_invalid"
    message = "This password reset link is not valid anymore."
