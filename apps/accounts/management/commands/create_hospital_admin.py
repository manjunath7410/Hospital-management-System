"""Create an initial Hospital Admin account safely via the service layer."""

from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.roles import ROLE_HOSPITAL_ADMIN, ensure_groups_exist
from apps.accounts.services import create_staff_user


class Command(BaseCommand):
    help = (
        "Create a Hospital Administrator account "
        "(enforces password validators and TOTP 2FA on first login)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--email", help="Administrator email address")
        parser.add_argument("--full-name", dest="full_name", help="Administrator full name")
        parser.add_argument("--phone", default="", help="Optional phone number")
        parser.add_argument("--password", help="Password (prefer interactive prompt if omitted)")

    def handle(self, *args, **options):
        ensure_groups_exist()
        email = (options.get("email") or input("Email address: ")).strip().lower()
        full_name = (options.get("full_name") or input("Full name: ")).strip()
        phone = (options.get("phone") or "").strip()
        password = options.get("password")
        if not password:
            password = getpass("Password: ")
            confirm = getpass("Password (again): ")
            if password != confirm:
                raise CommandError("Passwords did not match.")

        if not email or not full_name:
            raise CommandError("Both email and full name are required.")

        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc

        try:
            user = create_staff_user(
                email=email,
                full_name=full_name,
                phone=phone,
                password=password,
                role_names=[ROLE_HOSPITAL_ADMIN],
                actor=None,
            )
        except Exception as exc:
            raise CommandError(f"Could not create Hospital Admin: {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Hospital Admin created ({user.email}). On first login at /login/?portal=admin, "
                "they will be prompted to enroll TOTP 2FA at /2fa/setup/."
            )
        )
