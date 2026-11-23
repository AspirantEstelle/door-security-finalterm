from django.urls import path

from . import views

app_name = "events"
urlpatterns = [
    path("events/", views.web_list, name="list"),
    path("events/<uuid:event_id>/", views.web_detail, name="web-detail"),
    path("api/events/", views.Collection.as_view(), name="collection"),
    path("api/events/<uuid:event_id>/", views.Detail.as_view(), name="detail"),
    path("api/events/<uuid:event_id>/thumbnail/", views.Media.as_view(), {"kind": "thumbnail"}, name="thumbnail"),
    path("api/events/<uuid:event_id>/clip/", views.Media.as_view(), {"kind": "clip"}, name="clip"),
]
