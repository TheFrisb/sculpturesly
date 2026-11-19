from django import forms

from accounts.models import Address, User
from common.countries import COUNTRIES

PASSWORD_MAX_LENGTH = 4096
ADDRESS_USES = (("delivery", "Delivery"), ("billing", "Billing"))


class SignInForm(forms.Form):
    """Email address and password posted from the sign-in page."""

    email = forms.EmailField(max_length=254)
    password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class CreateAccountForm(forms.Form):
    """Name, email address and password posted from the create-account page."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)
    password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class EmailForm(forms.Form):
    """Email address a reset or confirmation link is asked for."""

    email = forms.EmailField(max_length=254)


class PasswordForm(forms.Form):
    """New password chosen through a password reset link."""

    password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class CurrentPasswordForm(forms.Form):
    """Current password that authorizes a change to the account."""

    current_password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class EmailChangeForm(CurrentPasswordForm):
    """New email address, authorized by the current password."""

    email = forms.EmailField(max_length=254)


class PasswordChangeForm(CurrentPasswordForm):
    """New password, authorized by the current one."""

    new_password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class NameForm(forms.ModelForm):
    """The account's first and last name, both required."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)

    class Meta:
        model = User
        fields = ("first_name", "last_name")


class AddressForm(forms.ModelForm):
    """A saved delivery address; the carrier needs the phone number."""

    country = forms.ChoiceField(choices=COUNTRIES)
    phone = forms.CharField(max_length=32)

    class Meta:
        model = Address
        fields = (
            "country",
            "first_name",
            "last_name",
            "street_address_1",
            "postal_code",
            "city",
            "phone",
            "is_default_shipping",
            "is_default_billing",
        )


class AddressDefaultForm(forms.Form):
    """Which default a saved address is made: delivery or billing."""

    use = forms.ChoiceField(choices=ADDRESS_USES)
