from django.urls import path

from . import views


app_name = "catalog"
urlpatterns = [
    path("", views.catalog, name="index"),
    path("futbolki/<slug:cut>/<slug:slug>/", views.product, name="product"),
    path("catalog/photo/<int:pk>/", views.photo, name="photo"),
]
