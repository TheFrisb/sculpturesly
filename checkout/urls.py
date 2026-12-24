from django.urls import path

from checkout import quote_views, views

app_name = "checkout"

urlpatterns = [
    path("checkout/", views.checkout, name="checkout"),
    path("checkout/discount/", views.discount, name="discount"),
    path("checkout/cancel/", views.cancel, name="cancel"),
    path("checkout/thank-you/<uuid:token>/", views.thank_you, name="thank-you"),
    path("delivery-price/", quote_views.quote_request, name="quote-request"),
    path("delivery-price/add/", quote_views.quote_add, name="quote-add"),
    path("delivery-price/<uuid:token>/", quote_views.quote, name="quote"),
    path(
        "delivery-price/<uuid:token>/email/",
        quote_views.quote_email,
        name="quote-email",
    ),
    path(
        "delivery-price/<uuid:token>/repeat/",
        quote_views.quote_repeat,
        name="quote-repeat",
    ),
    path(
        "delivery-price/<uuid:token>/checkout/",
        views.quote_checkout,
        name="quote-checkout",
    ),
    path(
        "delivery-price/<uuid:token>/discount/", views.discount, name="quote-discount"
    ),
    path("checkout/resume/<uuid:token>/", views.resume, name="resume"),
]
