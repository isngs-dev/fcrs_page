"""Unit tests for api.notifications.templates (S9.2, Scope §1).

Pure plain-text message builders -- no I/O. Covers:
- Each builder returns a non-empty (subject, body) tuple.
- password_reset_message's body contains the reset_url (and thus the token).
- reminder_message/booking_confirmation_message render the local wall-clock
  time for the given IANA timezone from a known UTC starts_at.
- No PII beyond what is intended (no stray tenant/visitor ids).
"""
from __future__ import annotations

from datetime import UTC, datetime

from api.notifications.templates import (
    booking_confirmation_message,
    password_reset_message,
    reminder_message,
)

# 2026-07-20T14:00:00Z -> 2026-07-20 10:00 local in America/New_York (EDT, UTC-4).
_STARTS_AT_UTC = datetime(2026, 7, 20, 14, 0, 0, tzinfo=UTC)
_TZ = "America/New_York"


def test_booking_confirmation_message_non_empty_subject_and_body() -> None:
    subject, body = booking_confirmation_message(starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert subject
    assert body


def test_booking_confirmation_message_renders_local_time() -> None:
    _subject, body = booking_confirmation_message(starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert "10:00" in body
    assert "2026-07-20" in body


def test_reminder_message_non_empty_subject_and_body() -> None:
    subject, body = reminder_message(offset="1h", starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert subject
    assert body


def test_reminder_message_renders_local_time() -> None:
    _subject, body = reminder_message(offset="24h", starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert "When: Monday, July 20 at 10:00 AM Eastern time" in body


def test_reminder_message_mentions_offset() -> None:
    subject, body = reminder_message(offset="3d", starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert "3 days" in subject and "3 days" in body
    assert "(3d)" not in subject  # the internal code is not customer-facing


def test_reminder_message_different_timezone_renders_different_local_time() -> None:
    _subject, body_ny = reminder_message(offset="1h", starts_at=_STARTS_AT_UTC, timezone="America/New_York")
    _subject2, body_utc = reminder_message(offset="1h", starts_at=_STARTS_AT_UTC, timezone="UTC")
    assert body_ny != body_utc
    assert "at 2:00 PM (UTC)" in body_utc


def test_password_reset_message_body_contains_reset_url() -> None:
    reset_url = "http://localhost:3000/reset-password?token=super-secret-raw-token-value"
    subject, body = password_reset_message(reset_url=reset_url)
    assert subject
    assert reset_url in body


def test_password_reset_message_is_pure_same_input_same_output() -> None:
    reset_url = "http://localhost:3000/reset-password?token=abc123"
    result1 = password_reset_message(reset_url=reset_url)
    result2 = password_reset_message(reset_url=reset_url)
    assert result1 == result2


def test_booking_confirmation_message_no_stray_pii_fields() -> None:
    subject, body = booking_confirmation_message(starts_at=_STARTS_AT_UTC, timezone=_TZ)
    combined = subject + body
    assert "tenant_id" not in combined
    assert "visitor_id" not in combined


def test_booking_confirmation_message_includes_calendly_link_when_given() -> None:
    link = "https://calendly.com/acme/intro"
    _subject, body = booking_confirmation_message(
        starts_at=_STARTS_AT_UTC, timezone=_TZ, calendly_link=link
    )
    assert link in body


def test_booking_confirmation_message_no_calendly_link_falls_back_to_contact_us() -> None:
    _subject, body = booking_confirmation_message(starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert "contact us" in body
    assert "calendly.com" not in body


def test_booking_confirmation_message_includes_meet_url_when_given() -> None:
    join_link = "https://meet.google.com/abc-defg-hij"
    _subject, body = booking_confirmation_message(
        starts_at=_STARTS_AT_UTC, timezone=_TZ, meet_url=join_link
    )
    assert join_link in body
    assert "Join the call:" in body


def test_booking_confirmation_message_no_meet_url_omits_join_line() -> None:
    _subject, body = booking_confirmation_message(starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert "Join the call:" not in body
    assert "meet.google.com" not in body


def test_reminder_message_includes_meet_url_when_given() -> None:
    join_link = "https://meet.google.com/abc-defg-hij"
    _subject, body = reminder_message(
        offset="1h", starts_at=_STARTS_AT_UTC, timezone=_TZ, meet_url=join_link
    )
    assert join_link in body
    assert "Join the call:" in body


def test_reminder_message_no_meet_url_omits_join_line() -> None:
    _subject, body = reminder_message(offset="1h", starts_at=_STARTS_AT_UTC, timezone=_TZ)
    assert "Join the call:" not in body
    assert "meet.google.com" not in body


# -- Personal, branded confirmation (spam scoring) ----------------------------


def test_booking_confirmation_is_personal_and_branded() -> None:
    """A bare unbranded 3-liner from 'Bookings' read as bulk mail to Gmail;
    the business name and the visitor's name make it a real transactional email."""
    subject, body = booking_confirmation_message(
        starts_at=_STARTS_AT_UTC, timezone=_TZ,
        business_name="Acme Roofing", visitor_name="Jane Smith",
        meet_url="https://meet.google.com/abc-defg-hij",
    )

    assert subject == "Your call with Acme Roofing is confirmed"
    assert body.startswith("Hi Jane,\n")
    assert "with Acme Roofing" in body
    assert "https://meet.google.com/abc-defg-hij" in body
    assert body.rstrip().endswith("Acme Roofing")  # signed by the business


def test_booking_confirmation_without_names_still_reads_naturally() -> None:
    subject, body = booking_confirmation_message(starts_at=_STARTS_AT_UTC, timezone=_TZ)

    assert subject == "Your call is confirmed"
    assert body.startswith("Hi there,\n")
    assert "None" not in subject + body


def test_rescheduled_confirmation_names_the_business() -> None:
    subject, _body = booking_confirmation_message(
        starts_at=_STARTS_AT_UTC, timezone=_TZ, business_name="Acme Roofing",
        rescheduled_from=datetime(2026, 7, 19, 14, 0, 0, tzinfo=UTC),
    )

    assert subject == "Your call with Acme Roofing has been rescheduled"


# -- Personal, branded reminders ----------------------------------------------


def test_reminder_is_personal_and_branded() -> None:
    subject, body = reminder_message(
        offset="24h", starts_at=_STARTS_AT_UTC, timezone=_TZ,
        business_name="Acme Roofing", visitor_name="Jane Smith",
        meet_url="https://meet.google.com/abc-defg-hij",
    )

    assert subject == "Reminder: your call with Acme Roofing is in 24 hours"
    assert body.startswith("Hi Jane,\n")
    assert "your call with Acme Roofing is coming up in 24 hours" in body
    assert "https://meet.google.com/abc-defg-hij" in body
    assert body.rstrip().endswith("Acme Roofing")


def test_the_reminder_reads_like_rebeccas_other_emails() -> None:
    """Owner, 2026-11-16: reminders should match the agent's professional booking emails."""
    _subject, body = reminder_message(
        offset="24h", starts_at=_STARTS_AT_UTC, timezone=_TZ,
        business_name="Acme Roofing", visitor_name="Jane Smith")
    paragraphs = body.split("\n\n")
    assert paragraphs[0] == "Hi Jane,"
    assert "walk you through how everything works" in body
    assert "reply to this email" in body
    assert "We look forward to speaking with you." in body
    assert body.rstrip().endswith("Kind regards,\nRebecca\nAI assistant for Acme Roofing")
    assert "{" not in body and "None" not in body  # never an unfilled placeholder


def test_reminder_without_names_still_reads_naturally() -> None:
    subject, body = reminder_message(offset="24h", starts_at=_STARTS_AT_UTC, timezone=_TZ)

    assert subject == "Reminder: your call is in 24 hours"
    assert body.startswith("Hi there,\n")
    assert "None" not in subject + body


# -- Fuller confirmations (plan 1.6, 2026-11-18) ------------------------------------------


def test_the_confirmation_carries_an_agenda_a_prep_question_and_a_manage_link() -> None:
    """What we'll cover (their own words), one question so the team can prepare, and a
    link to move or cancel -- for bookings made through Rebecca or the chat."""
    _subject, body = booking_confirmation_message(
        starts_at=_STARTS_AT_UTC, timezone=_TZ, business_name="Acme Roofing",
        visitor_name="Jane Smith",
        agenda=["SEO", "We want more roof replacement jobs"],
        prepare="What do you spend on marketing a month?",
        manage_url="https://api.example.com/public/bookings/tok")
    assert "What we'll cover:\n- SEO\n- We want more roof replacement jobs" in body
    assert ("To help us prepare, could you reply with: What do you spend on marketing "
            "a month?") in body
    assert ("Need to move or cancel it? Manage your booking: "
            "https://api.example.com/public/bookings/tok") in body
    assert "please contact us" not in body


def test_a_manage_link_is_preferred_over_calendly_and_nothing_empty_is_shown() -> None:
    _s, body = booking_confirmation_message(
        starts_at=_STARTS_AT_UTC, timezone=_TZ, calendly_link="https://calendly.com/acme",
        manage_url="https://api.example.com/public/bookings/tok", agenda=[], prepare=None)
    assert "https://api.example.com/public/bookings/tok" in body
    assert "calendly.com" not in body
    assert "What we'll cover" not in body and "help us prepare" not in body


def test_the_follow_up_after_the_call_thanks_them_and_offers_a_new_time() -> None:
    """Tester feedback 2026-12-01: "I did not attend ... I have not received any update"."""
    subject, body = reminder_message(
        offset="followup", starts_at=datetime(2026, 11, 30, 17, 0, tzinfo=UTC),
        timezone="America/New_York", business_name="Roof Engine", visitor_name="Patricia Lee")
    assert subject == "Following up on your call with Roof Engine"
    assert body.startswith("Hi Patricia,")
    assert "missed each other" in body and "reply to this email" in body
    assert "coming up" not in body and "Reminder" not in subject
