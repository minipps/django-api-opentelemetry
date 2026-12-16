"""A plain Django site. Other test modules add their own URLs to it."""

from __future__ import annotations

from django.urls import path

from . import views

urlpatterns = [
    path("async/", views.async_success),
    path("error/", views.sync_error),
    path("async-error/", views.async_error),
    path("status/500/", views.status_500),
    path("file/", views.file_response),
]
