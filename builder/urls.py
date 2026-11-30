from django.urls import path

from . import views


urlpatterns = [
    path("catalogue/", views.builder_catalogue, name="builder_catalogue"),
    path("quote/", views.builder_quote, name="builder_quote"),
]
