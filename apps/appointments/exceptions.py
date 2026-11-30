"""Domain exceptions for appointment booking and status workflow."""


class BookingError(Exception):
    """Base user-friendly error for appointment booking rules."""


class SlotUnavailableError(BookingError):
    """Raised when a requested slot is no longer available or collides under concurrency."""


class BookingRuleViolation(BookingError):
    """Raised when booking/reschedule/cancel violates business limits or cut-offs."""


class InvalidStatusTransition(BookingError):
    """Raised when an appointment status transition is disallowed."""
