from django.urls import path

from transfer import views

app_name = "transfer"

urlpatterns = [
    path("transfer/items/", views.item, name="item"),
    path("transfer/highlights/", views.highlights, name="highlights"),
    path("transfer/photos/<path:name>", views.photo, name="photo"),
    path("transfer/feeds/<slug:slug>/", views.feed, name="feed"),
]
