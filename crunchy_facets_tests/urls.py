"""Test URL configuration."""

from django.urls import include, path

urlpatterns = [
    path("facets/", include("crunchy_facets.urls")),
]
