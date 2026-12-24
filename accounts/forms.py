from django import forms

from accounts.models import Address, User
from common.countries import COUNTRIES
from common.vat import clean_vat_number

PASSWORD_MAX_LENGTH = 4096


class SignInForm(forms.Form):
    email = forms.EmailField(max_length=254)
    password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class CreateAccountForm(forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField(max_length=254)
    password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class EmailForm(forms.Form):
    """Email address to send a reset or confirmation link to."""

    email = forms.EmailField(max_length=254)


class PasswordForm(forms.Form):
    """New password chosen through a password reset link."""

    password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class CurrentPasswordForm(forms.Form):
    """Current password that authorizes a change to the account."""

    current_password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class EmailChangeForm(CurrentPasswordForm):
    email = forms.EmailField(max_length=254)


class PasswordChangeForm(CurrentPasswordForm):
    new_password = forms.CharField(strip=False, max_length=PASSWORD_MAX_LENGTH)


class NameForm(forms.ModelForm):
    """The account's first and last name, both required."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)

    class Meta:
        model = User
        fields = ("first_name", "last_name")


class AddressForm(forms.ModelForm):
    """Saved address; phone is required because the carrier needs it."""

    country = forms.ChoiceField(choices=COUNTRIES)
    phone = forms.CharField(max_length=32)

    class Meta:
        model = Address
        fields = (
            "country",
            "first_name",
            "last_name",
            "company",
            "vat_number",
            "street_address_1",
            "street_address_2",
            "postal_code",
            "city",
            "phone",
            "is_default_shipping",
            "is_default_billing",
        )

    def clean_vat_number(self) -> str:
        """Return the VAT number as it is stored, refusing one of the wrong shape."""
        return clean_vat_number(self.cleaned_data["vat_number"])
