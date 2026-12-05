"""URL routing for the Personalized Bulk Email Sender."""

from django.urls import path
from . import views

app_name = "mailer"

urlpatterns = [
    path("", views.index_view, name="index"),
    path("api/upload/", views.upload_recipients_view, name="upload_recipients"),
    path("api/campaigns/send/", views.send_campaign_view, name="send_campaign"),
    path(
        "api/campaigns/<uuid:campaign_id>/progress/",
        views.campaign_progress_view,
        name="campaign_progress",
    ),
    path("unsubscribe/<uuid:token>/", views.unsubscribe_view, name="unsubscribe"),
]
