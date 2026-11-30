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
    path("book/<uuid:doctor_id>/", views.book_select_view, name="book_select"),
    path("book/<uuid:doctor_id>/slots/", views.book_slots_htmx_view, name="book_slots"),
    path("book/<uuid:doctor_id>/confirm/", views.book_confirm_view, name="book_confirm"),
    path("appointments/", views.appointment_list_view, name="appointment_list"),
    path(
        "appointments/<uuid:appointment_id>/",
        views.appointment_detail_view,
        name="appointment_detail",
    ),
    path(
        "appointments/<uuid:appointment_id>/reschedule/",
        views.reschedule_view,
        name="reschedule",
    ),
    path(
        "appointments/<uuid:appointment_id>/reschedule/slots/",
        views.reschedule_slots_htmx_view,
        name="reschedule_slots",
    ),
    path(
        "appointments/<uuid:appointment_id>/cancel/",
        views.cancel_view,
        name="cancel",
    ),
    path(
        "appointments/<uuid:appointment_id>/notes/",
        views.visit_note_view,
        name="visit_note",
    ),
    path(
        "appointments/<uuid:appointment_id>/prescription/print/",
        views.prescription_print_view,
        name="prescription_print",
    ),
    path("profile/", views.profile_view, name="profile"),
    path("profile/password/", views.change_password_view, name="change_password"),
]
