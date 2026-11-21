from django.urls import path

from mailer import views

app_name = "mailer"

urlpatterns = [
    path("mailer/webhook/", views.webhook, name="webhook"),
]
