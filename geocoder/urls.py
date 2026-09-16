from django.urls import path
from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("login/", views.login_view, name="login"),
    path("upload/", views.upload_file, name="upload"),
    path("download/<str:filename>/", views.download_file, name="download"),
]
