"""URL patterns for the patient portal."""

from django.urls import path

from . import views

app_name = "portal"

urlpatterns = [
    path("", views.home_view, name="home"),
    path("departments/", views.department_list_view, name="department_list"),
    path("doctors/", views.doctor_list_view, name="doctor_list"),
    path("doctors/<uuid:doctor_id>/", views.doctor_detail_view, name="doctor_detail"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    path("profile/", views.profile_view, name="profile"),
    path("profile/password/", views.change_password_view, name="change_password"),
]
