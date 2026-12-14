"""Plain-text notification message builders (S9.2, Scope §1).

Pure, no I/O -- each function returns ``(subject, body)``. No templating
engine; the SMTP provider derives the HTML part from this plain text. Times
are rendered in the event's stored IANA ``timezone`` via ``zoneinfo`` --
times are stored UTC, displayed local.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

# Offsets are human-readable labels used only in the message text.
_OFFSET_LABELS: dict[str, str] = {
    "3d": "3 days",
    "24h": "24 hours",
    "1h": "1 hour",
}


def _local_wall_clock(starts_at: datetime, timezone: str) -> str:
    """Render ``starts_at`` (any tz-aware datetime) in the local ``timezone``."""
    local = starts_at.astimezone(ZoneInfo(timezone))
    return local.strftime("%Y-%m-%d %H:%M %Z")


def booking_confirmation_message(
    *,
    starts_at: datetime,
    timezone: str,
    calendly_link: str | None = None,
    meet_url: str | None = None,
    rescheduled_from: datetime | None = None,
    business_name: str | None = None,
    visitor_name: str | None = None,
    agenda: list[str] | None = None,
    prepare: str | None = None,
    manage_url: str | None = None,
) -> tuple[str, str]:
    """Build the ``(subject, body)`` for a booking-confirmation email.

    Plan 1.6: ``agenda`` (what they told us, in their words) becomes "What we'll cover";
    ``prepare`` is one question the team still needs; ``manage_url`` (the signed page to move
    or cancel a booking made through Rebecca or the chat) is preferred over a Calendly link.
    Each is left out entirely when absent.

    ``business_name`` (the chatbot's client) and ``visitor_name`` make it a
    personal, branded transactional email -- the bare unbranded version from a
    shared "Bookings" sender was landing in Gmail spam. Both are optional;
    without them the wording stays natural ("Hi there", no "with X").

    ``rescheduled_from``: the old slot's start when this booking replaces an
    earlier one -- the email then says so.

    ``calendly_link``, when the tenant has one configured, replaces the
    generic "contact us" fallback line with a direct reschedule/manage link.
    ``meet_url`` (SR-22), when the calendar sync created a Google Meet
    conference, adds a join-link line -- omitted entirely (not a placeholder
    line) when there isn't one, so the email never implies a call method
    that doesn't exist.
    """
    when = _local_wall_clock(starts_at, timezone)
    business = (business_name or "").strip()
    with_business = f" with {business}" if business else ""
    first_name = (visitor_name or "").strip().split(" ")[0]
    subject = (
        f"Your call{with_business} has been rescheduled"
        if rescheduled_from
        else f"Your call{with_business} is confirmed"
    )
    moved_line = (
        f"\nThis replaces your earlier booking on {_local_wall_clock(rescheduled_from, timezone)}."
        if rescheduled_from
        else ""
    )
    reschedule_line = (
        f"Need to move or cancel it? Manage your booking: {manage_url}"
        if manage_url
        else f"Need to reschedule? Manage your booking here: {calendly_link}"
        if calendly_link
        else "If you need to reschedule, please contact us."
    )
    topics = [t for t in (agenda or []) if t.strip()]
    agenda_block = ("\n\nWhat we'll cover:\n" + "\n".join(f"- {t}" for t in topics)
                    if topics else "")
    prepare_line = f"\n\nTo help us prepare, could you reply with: {prepare}" if prepare else ""
    meet_line = f"\n\nJoin the call: {meet_url}" if meet_url else ""
    sign_off = f"Thanks,\n{business}" if business else "Thanks!"
    body = (
        f"Hi {first_name or 'there'},\n\n"
        f"Your call{with_business} is confirmed.\n\n"
        f"When: {when}"
        f"{moved_line}"
        f"{meet_line}"
        f"{agenda_block}"
        f"{prepare_line}\n\n"
        f"{reschedule_line}\n\n"
        f"{sign_off}"
    )
    return subject, body


def rep_booking_notification_message(
    *,
    starts_at: datetime,
    timezone: str,
    visitor_name: str | None,
    visitor_email: str | None,
    visitor_phone: str | None,
    meet_url: str | None = None,
    rescheduled_from: datetime | None = None,
) -> tuple[str, str]:
    """Build the ``(subject, body)`` telling the calendar owner (the rep) a
    visitor booked a call. Same omit-if-absent rule for every optional line.
    """
    when = _local_wall_clock(starts_at, timezone)
    who = visitor_name or visitor_email or "A website visitor"
    if rescheduled_from:
        subject = f"Call rescheduled: {who}"
        lines = [
            f"{who} rescheduled their call with you.", "", f"When: {when}",
            f"Previously: {_local_wall_clock(rescheduled_from, timezone)}",
        ]
    else:
        subject = f"New call booked: {who}"
        lines = [f"{who} booked a call with you.", "", f"When: {when}"]
    if visitor_name:
        lines.append(f"Name: {visitor_name}")
    if visitor_email:
        lines.append(f"Email: {visitor_email}")
    if visitor_phone:
        lines.append(f"Phone: {visitor_phone}")
    if meet_url:
        lines += ["", f"Join the call: {meet_url}"]
    return subject, "\n".join(lines)


def reminder_message(
    *,
    offset: str,
    starts_at: datetime,
    timezone: str,
    meet_url: str | None = None,
    business_name: str | None = None,
    visitor_name: str | None = None,
) -> tuple[str, str]:
    """Build the ``(subject, body)`` for a reminder email at ``offset`` before the call.

    ``meet_url`` (SR-22): same omit-if-absent rule as
    ``booking_confirmation_message`` -- a reminder with nowhere to click
    would be worse than one that just states the time.

    ``business_name``/``visitor_name``: same personal, branded wording as
    ``booking_confirmation_message`` (both optional).
    """
    # Owner, 2026-11-16: the same professional voice as Rebecca's booking e-mails, in place
    # of the site's own (broken) reminders. Lazy: email_agent imports this package.
    from api.email_agent.composer import meeting_when  # noqa: PLC0415

    when = meeting_when(starts_at, timezone)
    label = _OFFSET_LABELS.get(offset, offset)
    business = (business_name or "").strip()
    with_business = f" with {business}" if business else ""
    first_name = (visitor_name or "").strip().split(" ")[0]
    signature = f"Rebecca\nAI assistant for {business}" if business else "Rebecca"
    if offset == "followup":  # after the call (tester feedback 2026-12-01)
        return (f"Following up on your call{with_business}", (
            f"Hi {first_name or 'there'},\n\n"
            f"Thank you for booking a call{with_business} ({when}). We hope it was helpful.\n\n"
            "If we missed each other, or you'd like to talk again, just reply to this email "
            "with a day and time that suits you and we'll set it up.\n\n"
            "And if any questions came up after the call, reply here and our team will get "
            "back to you.\n\n"
            f"Kind regards,\n{signature}"))
    subject = f"Reminder: your call{with_business} is in {label}"
    meet_line = f"\nJoin the call: {meet_url}" if meet_url else ""
    body = (
        f"Hi {first_name or 'there'},\n\n"
        f"This is a friendly reminder that your call{with_business} is coming up in "
        f"{label}.\n\n"
        f"When: {when}{meet_line}\n\n"
        "On the call, our team will walk you through how everything works and answer your "
        "questions in detail. No preparation is needed.\n\n"
        "If you need a different time, just reply to this email and we'll find another "
        "slot.\n\n"
        "We look forward to speaking with you.\n\n"
        f"Kind regards,\n{signature}"
    )
    return subject, body


def welcome_admin_message(
    *, client_name: str, email: str, password: str | None, login_url: str
) -> tuple[str, str]:
    """Build the ``(subject, body)`` for a new client admin's login details.

    ``password`` is the server-generated one (the platform admin chose to have
    it emailed); ``None`` when the platform admin set it themselves -- that
    password is never emailed.
    """
    subject = f"Your {client_name} chatbot console login"
    password_line = (
        f"Password: {password}\n"
        if password
        else "Password: the one your administrator set for you\n"
    )
    body = (
        f"Your chatbot console for {client_name} is ready.\n\n"
        f"Sign in at: {login_url}\n"
        f"Email: {email}\n"
        f"{password_line}\n"
        "To choose your own password, click \"Forgot password\" on the sign-in page and "
        "we'll email you a link to set a new one.\n\n"
        "Please keep these details private."
    )
    return subject, body


def password_reset_message(*, reset_url: str) -> tuple[str, str]:
    """Build the ``(subject, body)`` for a password-reset email.

    The raw token lives ONLY in ``reset_url`` -- the caller must never pass
    the raw token anywhere else (dedupe_key/payload/logs must carry only its
    hash, per S9.2 decision 1/4).
    """
    subject = "Reset your password"
    body = (
        "We received a request to reset your password.\n\n"
        f"Click the link below to choose a new password:\n{reset_url}\n\n"
        "If you did not request this, you can safely ignore this email."
    )
    return subject, body
