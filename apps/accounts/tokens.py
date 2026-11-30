"""Single-use email verification token generator."""

from django.contrib.auth.tokens import PasswordResetTokenGenerator


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    """Invalidates the token automatically once email_verified_at is populated."""

    def _make_hash_value(self, user, timestamp):
        verified_ts = (
            user.email_verified_at.isoformat() if user.email_verified_at is not None else ""
        )
        return f"{user.pk}{timestamp}{user.is_active}{verified_ts}"


email_verification_token = EmailVerificationTokenGenerator()
