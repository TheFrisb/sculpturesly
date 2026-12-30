from django.urls import path

from analytics import views

app_name = "analytics"

urlpatterns = [
    path("feeds/<slug:platform>.csv", views.catalog_feed, name="catalog-feed"),
    path(
        "feeds/<slug:platform>.txt",
        views.catalog_feed,
        {"is_tabbed": True},
        name="catalog-feed-text",
    ),
    path("landing/", views.landing, name="landing"),
]
