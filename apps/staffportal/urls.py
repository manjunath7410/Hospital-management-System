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
    # Doctor own schedule & leave
    path("doctor/schedule/", views.doctor_own_schedule_view, name="doctor_schedule"),
    path("doctor/leave/", views.doctor_leave_request_view, name="doctor_leave"),
    # Hospital Admin directory & scheduling
    path("admin/departments/", views.admin_departments_view, name="admin_departments"),
    path(
        "admin/departments/<uuid:department_id>/",
        views.admin_department_edit_view,
        name="admin_department_edit",
    ),
    path("admin/doctors/", views.admin_doctors_view, name="admin_doctors"),
    path(
        "admin/doctors/<uuid:doctor_id>/",
        views.admin_doctor_edit_view,
        name="admin_doctor_edit",
    ),
    path(
        "admin/schedules/<uuid:doctor_id>/",
        views.admin_doctor_schedule_view,
        name="admin_doctor_schedule",
    ),
    path(
        "admin/schedules/<uuid:doctor_id>/remove/<uuid:schedule_id>/",
        views.admin_schedule_remove_view,
        name="admin_schedule_remove",
    ),
    path("admin/leave/", views.admin_leave_list_view, name="admin_leave_list"),
    path(
        "admin/leave/<uuid:exception_id>/approve/",
        views.admin_leave_review_view,
        {"approve": True},
        name="admin_leave_approve",
    ),
    path(
        "admin/leave/<uuid:exception_id>/reject/",
        views.admin_leave_review_view,
        {"approve": False},
        name="admin_leave_reject",
    ),
    path("admin/holidays/", views.admin_holidays_view, name="admin_holidays"),
    path(
        "admin/holidays/<uuid:holiday_id>/delete/",
        views.admin_holiday_delete_view,
        name="admin_holiday_delete",
    ),
]
