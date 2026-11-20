from django.urls import path

from blog import views
from blog.feeds import LatestPostsFeed

app_name = "blog"

urlpatterns = [
    path("blog/", views.index, name="index"),
    path("blog/rss.xml", LatestPostsFeed(), name="feed"),
    path("blog/draft/preview/", views.preview, name="preview"),
    path("blog/topic/<slug:slug>/", views.index, name="topic"),
    path("blog/<slug:slug>/", views.post, name="post"),
]
