from django.urls import path

from checkout import views

app_name = "checkout"

urlpatterns = [
    path("checkout/", views.checkout, name="checkout"),
    path("checkout/discount/", views.discount, name="discount"),
    path("checkout/cancel/", views.cancel, name="cancel"),
    path("checkout/thank-you/<uuid:token>/", views.thank_you, name="thank-you"),
    path("checkout/resume/<uuid:token>/", views.resume, name="resume"),
]
