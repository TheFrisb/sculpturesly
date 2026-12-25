from django.urls import path

from blog.feeds import JournalFeed, TopicFeed
from blog.views import reading, writing

app_name = "blog"

urlpatterns = [
    path("blog/", reading.index, name="index"),
    path("blog/rss.xml", JournalFeed(), name="feed"),
    path("blog/how-we-write/", reading.how_we_write, name="how"),
    path("blog/topic/<slug:slug>/", reading.topic, name="topic"),
    path("blog/topic/<slug:slug>/rss.xml", TopicFeed(), name="topic_feed"),
    path("blog/draft/search/", writing.search, name="write_search"),
    path("blog/draft/row/", writing.row, name="write_row"),
    path("blog/draft/cutout/", writing.cutout, name="write_cutout"),
    path("blog/draft/photos/", writing.photos, name="write_photos"),
    path("blog/draft/photos/<int:pk>/", writing.photo, name="write_photo"),
    path("blog/draft/photos/<int:pk>/turn/", writing.turn, name="write_turn"),
    path("blog/draft/<int:pk>/", writing.story, name="write"),
    path("blog/draft/<int:pk>/preview/", reading.preview, name="preview"),
    path("blog/draft/<int:pk>/<slug:action>/", writing.act, name="write_act"),
    path("blog/<slug:slug>/", reading.story, name="post"),
]
