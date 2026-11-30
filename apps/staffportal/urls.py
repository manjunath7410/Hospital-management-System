"""URL patterns for the staff administration portal (/staff/)."""

from django.urls import path

from . import views

app_name = "staffportal"

urlpatterns = [
    path("", views.staff_home_view, name="home"),
    path("account/", views.staff_account_view, name="account"),
    path("account/password/", views.staff_change_password_view, name="change_password"),
    # Reception operations
    path("queue/", views.reception_queue_view, name="reception_queue"),
    path(
        "reschedule-queue/",
        views.reception_needs_reschedule_view,
        name="reception_needs_reschedule",
    ),
    path("patients/", views.reception_patient_search_view, name="reception_patients"),
    path(
        "patients/register/",
        views.reception_patient_register_view,
        name="reception_patient_register",
    ),
    path(
        "patients/<uuid:patient_id>/",
        views.staff_patient_detail_view,
        name="patient_detail",
    ),
    path(
        "patients/<uuid:patient_id>/edit/",
        views.reception_patient_edit_view,
        name="reception_patient_edit",
    ),
    path(
        "patients/<uuid:patient_id>/link/",
        views.reception_patient_link_view,
        name="reception_patient_link",
    ),
    path(
        "patients/<uuid:patient_id>/book/",
        views.reception_book_view,
        name="reception_book",
    ),
    path(
        "patients/<uuid:patient_id>/slots/",
        views.reception_book_slots_htmx_view,
        name="reception_book_slots",
    ),
    path(
        "appointments/<uuid:appointment_id>/checkin/",
        views.reception_checkin_view,
        name="reception_checkin",
    ),
    path(
        "appointments/<uuid:appointment_id>/noshow/",
        views.reception_noshow_view,
        name="reception_noshow",
    ),
    path(
        "appointments/<uuid:appointment_id>/reschedule/",
        views.reception_reschedule_view,
        name="reception_reschedule",
    ),
    path(
        "appointments/<uuid:appointment_id>/reschedule/slots/",
        views.reception_reschedule_slots_htmx_view,
        name="reception_reschedule_slots",
    ),
    path(
        "appointments/<uuid:appointment_id>/cancel/",
        views.reception_cancel_view,
        name="reception_cancel",
    ),
    # Doctor consultations, visit notes, own schedule & leave
    path("doctor/today/", views.doctor_today_view, name="doctor_today"),
    path(
        "doctor/appointments/<uuid:appointment_id>/",
        views.doctor_consultation_view,
        name="doctor_consultation",
    ),
    path(
        "doctor/appointments/<uuid:appointment_id>/start/",
        views.doctor_start_consultation_view,
        name="doctor_start_consultation",
    ),
    path(
        "doctor/appointments/<uuid:appointment_id>/complete/",
        views.doctor_complete_consultation_view,
        name="doctor_complete_consultation",
    ),
    path(
        "doctor/appointments/<uuid:appointment_id>/notes/",
        views.doctor_save_note_view,
        name="doctor_save_note",
    ),
    path(
        "doctor/appointments/<uuid:appointment_id>/notes/finalise/",
        views.doctor_finalise_note_view,
        name="doctor_finalise_note",
    ),
    path(
        "doctor/appointments/<uuid:appointment_id>/notes/amend/",
        views.doctor_amend_note_view,
        name="doctor_amend_note",
    ),
    path(
        "doctor/appointments/<uuid:appointment_id>/prescription/add/",
        views.doctor_add_prescription_view,
        name="doctor_add_prescription",
    ),
    path("doctor/schedule/", views.doctor_own_schedule_view, name="doctor_schedule"),
    path("doctor/leave/", views.doctor_leave_request_view, name="doctor_leave"),
    # Hospital Admin directory, staff & scheduling
    path("admin/dashboard/", views.admin_dashboard_view, name="admin_dashboard"),
    path("admin/reports/", views.admin_reports_view, name="admin_reports"),
    path("admin/reports/export/", views.admin_reports_export_view, name="admin_reports_export"),
    path("admin/audit-logs/", views.admin_audit_logs_view, name="admin_audit_logs"),
    path("admin/staff/", views.admin_staff_list_view, name="admin_staff_list"),
    path("admin/staff/<uuid:user_id>/", views.admin_staff_edit_view, name="admin_staff_edit"),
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
