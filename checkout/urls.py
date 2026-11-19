from django.urls import path

from checkout import views

app_name = "checkout"

urlpatterns = [
    path("checkout/", views.checkout_mock, name="checkout-mock"),
    path("checkout/thank-you/", views.thank_you_mock, name="thank-you-mock"),
]
