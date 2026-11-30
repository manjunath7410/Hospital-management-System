"""URL patterns for the staff administration portal (/staff/)."""

from django.urls import path

from . import views

app_name = "staffportal"

urlpatterns = [
    path("", views.staff_home_view, name="home"),
    path("account/", views.staff_account_view, name="account"),
    path("account/password/", views.staff_change_password_view, name="change_password"),
    path(
        "patients/<uuid:patient_id>/",
        views.staff_patient_detail_view,
        name="patient_detail",
    ),
]
