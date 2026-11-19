from django.urls import path
from django.views.generic import RedirectView

from accounts.views import addresses, auth, details, orders

app_name = "accounts"

urlpatterns = [
    path("account/", RedirectView.as_view(pattern_name="accounts:orders")),
    path("account/sign-in/", auth.sign_in, name="sign-in"),
    path("account/sign-out/", auth.sign_out, name="sign-out"),
    path("account/create/", auth.create_account, name="create"),
    path("account/password/forgot/", auth.password_forgot, name="password-forgot"),
    path(
        "account/password/reset/<str:uidb64>/<str:token>/",
        auth.password_reset,
        name="password-reset",
    ),
    path("account/email/verify/<str:token>/", auth.email_verify, name="email-verify"),
    path("account/email/resend/", auth.email_resend, name="email-resend"),
    path("account/orders/", orders.orders, name="orders"),
    path("account/order/<int:number>/", orders.order, name="order"),
    path("account/address/add/", addresses.address_add, name="address-add"),
    path("account/address/<int:pk>/", addresses.address_edit, name="address-edit"),
    path(
        "account/address/<int:pk>/default/",
        addresses.address_default,
        name="address-default",
    ),
    path(
        "account/address/<int:pk>/remove/",
        addresses.address_remove,
        name="address-remove",
    ),
    path("account/details/", details.details, name="details"),
    path("account/details/name/", details.details_name, name="details-name"),
    path("account/details/email/", details.details_email, name="details-email"),
    path(
        "account/details/password/", details.details_password, name="details-password"
    ),
    path("account/delete/", details.account_delete, name="delete"),
]
