"""Idempotent management command to ensure HMS role groups exist."""

from django.core.management.base import BaseCommand

from apps.accounts.roles import ALL_ROLES, ensure_groups_exist


class Command(BaseCommand):
    help = "Create or verify the HMS Django role groups."

    def handle(self, *args, **options):
        ensure_groups_exist()
        self.stdout.write(self.style.SUCCESS(f"Verified HMS role groups: {', '.join(ALL_ROLES)}"))
