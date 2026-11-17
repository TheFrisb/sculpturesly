from django.urls import path
from django.views.generic import RedirectView

from accounts.views import addresses, auth, details, orders

app_name = "accounts"

urlpatterns = [
    path("account/", RedirectView.as_view(pattern_name="accounts:orders")),
    path("account/sign-in/", auth.sign_in, name="sign-in"),
    path("account/create/", auth.create_account, name="create"),
    path("account/password/forgot/", auth.password_forgot, name="password-forgot"),
    path(
        "account/password/reset/<str:uidb64>/<str:token>/",
        auth.password_reset,
        name="password-reset",
    ),
    path("account/email/verify/<str:token>/", auth.email_verify, name="email-verify"),
    path("account/orders/", orders.orders, name="orders"),
    path("account/order/<int:number>/", orders.order, name="order"),
    path("account/addresses/", addresses.addresses, name="addresses"),
    path("account/address/add/", addresses.address_add, name="address-add"),
    path("account/address/<int:pk>/", addresses.address_edit, name="address-edit"),
    path("account/details/", details.details, name="details"),
]
