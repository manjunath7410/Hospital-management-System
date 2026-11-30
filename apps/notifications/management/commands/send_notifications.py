"""Idempotent management command to process pending notification outbox rows."""

from django.core.management.base import BaseCommand

from apps.notifications.services import process_pending_notifications


class Command(BaseCommand):
    help = "Deliver due notification outbox items safely using row locks and backoff retries."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=100,
            help="Maximum number of pending outbox notifications to process in one run.",
        )

    def handle(self, *args, **options):
        summary = process_pending_notifications(limit=options["limit"])
        self.stdout.write(
            self.style.SUCCESS(
                "Notifications processed={processed} sent={sent} retried={retried} "
                "failed={failed} cancelled={cancelled}".format(**summary)
            )
        )
