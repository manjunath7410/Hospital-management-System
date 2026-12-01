"""URL patterns for authentication, email verification, password reset, and 2FA."""

from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("register/", views.register_view, name="register"),
    path("register/pending/", views.register_pending_view, name="register_pending"),
    path("verify-email/resend/", views.resend_verification_view, name="resend_verification"),
    path("verify-email/<uidb64>/<token>/", views.verify_email_view, name="verify_email"),
    path("login/", views.login_view, name="login"),
    path("first-time-signin/", views.first_time_admin_signin_view, name="first_time_admin"),
    path("logout/", views.logout_view, name="logout"),
    path("password-reset/", views.password_reset_view, name="password_reset"),
    path("password-reset/done/", views.password_reset_done_view, name="password_reset_done"),
    path(
        "password-reset/<uidb64>/<token>/",
        views.AuditedPasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        views.password_reset_complete_view,
        name="password_reset_complete",
    ),
    path("2fa/setup/", views.two_factor_setup_view, name="2fa_setup"),
    path("2fa/verify/", views.two_factor_verify_view, name="2fa_verify"),
]
