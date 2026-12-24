"""A10 intake parsing -- pure functions: notification e-mail fields, form payload
normalisation, consent answers, Gmail forwarding confirmation, timezone inference."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from api.intake import parsers

_META = """You have a new lead!

Form: Spring roof check-ups
Full name: Jane Doe
Email: Jane.Doe@Example.com
Phone number: (202) 555-0123
What service do you need?: Flat roof repair
I agree to be contacted by phone, including by an AI assistant: Yes

View this lead in Meta Business Suite.
"""


def test_label_value_lines_are_read() -> None:
    fields = parsers.label_values(_META)
    assert fields["Full name"] == "Jane Doe"
    assert fields["Phone number"] == "(202) 555-0123"
    assert fields["What service do you need?"] == "Flat roof repair"
    assert "View this lead in Meta Business Suite." not in fields


def test_label_on_one_line_value_on_the_next() -> None:
    fields = parsers.label_values("Full name:\nJane Doe\n\nEmail:\njane@example.com\n")
    assert fields == {"Full name": "Jane Doe", "Email": "jane@example.com"}


def test_html_notification_is_flattened() -> None:
    html = ("<table><tr><td>Full name:</td><td>Jane Doe</td></tr>"
            "<tr><td>Email:</td><td><a href='mailto:jane@example.com'>jane@example.com</a></td>"
            "</tr></table><script>alert(1)</script>")
    fields = parsers.label_values(parsers.html_to_text(html))
    assert fields["Full name"] == "Jane Doe" and fields["Email"] == "jane@example.com"


def test_normalise_maps_aliases_and_keeps_other_answers() -> None:
    lead = parsers.normalise(parsers.label_values(_META))
    assert lead.values["name"] == "Jane Doe"
    assert lead.values["email"] == "Jane.Doe@Example.com"
    assert lead.values["phone"] == "(202) 555-0123"
    assert lead.form == "Spring roof check-ups"
    assert lead.call_consent is True
    assert lead.answers == {"What service do you need?": "Flat roof repair"}


@pytest.mark.parametrize(("payload", "consent"), [
    ({"email": "a@b.com", "call_consent": "yes"}, True),
    ({"email": "a@b.com", "consent_to_call": "on"}, True),
    ({"email": "a@b.com", "call_consent": "no"}, False),
    ({"email": "a@b.com", "I agree to receive calls": "true"}, True),
    ({"email": "a@b.com", "phone": "2025550123"}, False),  # a phone number is not consent
])
def test_call_consent_answer(payload: dict[str, str], consent: bool) -> None:
    assert parsers.normalise(payload).call_consent is consent


def test_web_form_extras() -> None:
    lead = parsers.normalise({"first_name": "Jane", "last_name": "Doe", "email": "j@x.com",
                              "submission_id": "sub-9", "campaign": "Fall promo",
                              "form": "Roof quote", "timezone": "America/Chicago"})
    assert lead.values["name"] == "Jane Doe"
    assert lead.values["timezone"] == "America/Chicago"
    assert (lead.submission_id, lead.campaign, lead.form) == ("sub-9", "Fall promo", "Roof quote")


def test_gmail_forwarding_confirmation_code() -> None:
    subject = "(#123456789) Gmail Forwarding Confirmation - Receive Mail from rebecca@acme.com"
    assert parsers.gmail_confirmation("forwarding-noreply@google.com", subject) == "123456789"
    assert parsers.gmail_confirmation("someone@google.com", subject) is None
    assert parsers.gmail_confirmation("forwarding-noreply@google.com", "Hello") is None


@pytest.mark.parametrize(("e164", "zone"), [
    ("+12025550123", "America/New_York"),
    ("+14155550100", "America/Los_Angeles"),
    ("+18884810711", None),   # toll-free: no single zone
    ("+12085550100", None),   # Idaho spans two zones: don't guess
    ("+442079460958", None),  # outside the US market
    # Owner, 2026-11-24: India is the test market and has one zone -- a +91 form lead with no
    # zone of its own was never called (CONTACT_TIMEZONE_UNKNOWN).
    ("+919876543210", "Asia/Kolkata"),
    (None, None),
])
def test_timezone_only_when_unambiguous(e164: str | None, zone: str | None) -> None:
    assert parsers.infer_timezone(e164) == zone


def test_trusted_sender() -> None:
    trusted = ["facebookmail.com"]
    assert parsers.trusted_sender("notification@facebookmail.com", trusted)
    assert parsers.trusted_sender("x@mail.facebookmail.com", trusted)
    assert not parsers.trusted_sender("x@facebookmail.com.evil.io", trusted)
    assert not parsers.trusted_sender("x@notfacebookmail.com", trusted)


# -- A call booked on the form (roofengine, 2026-11-06) ---------------------------------------

_NOV20_330PM_NY = datetime(2026, 11, 20, 20, 30, tzinfo=UTC)


@pytest.mark.parametrize("fields", [
    {"Booking Date": "2026-11-20", "Booking Time": "15:30", "Time zone": "America/New_York"},
    {"Preferred date": "11/20/2026", "Preferred time": "3:30 PM", "Timezone": "America/New_York"},
    {"Call date": "November 20, 2026", "Call time": "3:30pm", "Time Zone": "America/New_York"},
    {"Booking": "Friday, November 20, 2026 at 3:30 PM (America/New_York)"},
    {"Scheduled call": "2026-11-20 15:30 America/New_York"},
])
def test_a_booked_call_is_read_from_the_form(fields: dict[str, str]) -> None:
    lead = parsers.normalise({"Name": "Jane Doe", "Email": "jane@example.com", **fields})
    assert lead.booking == (_NOV20_330PM_NY, "America/New_York")


@pytest.mark.parametrize("fields", [
    {"Booking Date": "2026-11-20", "Booking Time": "15:30"},     # no zone, none to fall back on
    {"Booking Date": "2026-11-20", "Time zone": "America/New_York"},  # no time
    {"Booking": "next Friday afternoon", "Time zone": "America/New_York"},  # can't be read
    {"Booking Date": "2026-11-20", "Booking Time": "15:30", "Time zone": "Mars/Base"},
    {"Booking": "Skipped"},
    {"Message": "Can we talk on 2026-11-20 at 15:30 America/New_York?"},  # not a booking field
])
def test_no_booking_unless_date_time_and_zone_are_all_clear(fields: dict[str, str]) -> None:
    assert parsers.normalise({"Email": "jane@example.com", **fields}).booking is None


def test_the_phones_zone_fills_in_a_booking_without_one() -> None:
    lead = parsers.normalise({"Booking Date": "2026-11-20", "Booking Time": "15:30"})
    assert parsers.booking_at(lead, default_zone="America/New_York") == (
        _NOV20_330PM_NY, "America/New_York")


_ROOF_ENGINE = """Name: Zachary Albers
Company: Zachary albers
Email: albers.zachari@gmail.com
Phone: (907) 606-0779
Service: Google Ads (PPC)
Message: Work
Call scheduled: 2026-11-03 at 09:58 (America/Anchorage)
Meet link: https://meet.google.com/jtm-rjfr-khr
"""


def test_the_roof_engine_inquiry_email() -> None:
    """The real paid@isngs.com e-mail from the roofengine form (2026-11-04)."""
    lead = parsers.normalise(parsers.label_values(_ROOF_ENGINE))
    assert lead.values == {"name": "Zachary Albers", "email": "albers.zachari@gmail.com",
                           "phone": "(907) 606-0779"}
    assert lead.booking == (datetime(2026, 11, 3, 18, 58, tzinfo=UTC), "America/Anchorage")
    assert lead.answers["Meet link"] == "https://meet.google.com/jtm-rjfr-khr"
    assert lead.call_consent is False  # no consent line yet: email only, no AI call


# -- Country code chosen on the form (owner, 2026-11-24) -----------------------------------------
# The landing form now has a country-code picker: +1 is called on Telnyx, +91 on the Indian
# Plivo number. Sent apart from the number, a bare 10-digit Indian number was read as American.


@pytest.mark.parametrize(("code", "phone", "e164"), [
    ("+91", "98765 43210", "+919876543210"),
    ("91", "9876543210", "+919876543210"),
    ("India (+91)", "98765-43210", "+919876543210"),
    ("IN +91", "(987) 654-3210", "+919876543210"),
    ("+1", "(786) 823-3553", "+17868233553"),
    ("US (+1)", "7868233553", "+17868233553"),
    ("+91", "+91 98765 43210", "+919876543210"),   # the number already carries it
    ("+91", "919876543210", "+919876543210"),      # ...without the plus
])
def test_a_country_code_field_is_joined_to_the_number(code: str, phone: str, e164: str) -> None:
    from common.phone import to_e164

    for label in ("Country code", "country_code", "Phone country code", "Dial code"):
        out = parsers.normalise({"Name": "Jane", "Phone": phone, label: code})
        assert to_e164(out.values["phone"]) == e164, (label, code, phone)
        assert not any("code" in key.lower() for key in out.answers)  # not a form answer


def test_without_a_country_code_field_the_number_is_read_as_before() -> None:
    out = parsers.normalise({"Name": "Jane", "Phone": "(202) 555-0123"})
    assert out.values["phone"] == "(202) 555-0123"


# -- Numbers that can't exist (live 2026-11-28/30: Telnyx refused +1 555-123-4567 and Indian
# mobiles typed without +91, which became +1 992..., +1 932...) ------------------------------


@pytest.mark.parametrize(("e164", "real"), [
    ("+15551234567", False), ("+19920616857", False), ("+19321865108", False),
    ("+12025550123", True), ("+919890068591", True), ("+17868233553", True),
    ("not a number", False), ("", False)])
def test_which_numbers_can_exist(e164: str, real: bool) -> None:
    from api.intake.parsers import real_number

    assert real_number(e164) is real


@pytest.mark.parametrize(("payload", "texts"), [
    ({"smsConsent": "yes"}, True),
    ({"sms_consent": "on"}, True),
    ({"textConsent": "yes"}, False),  # sent by the old box that covered calls and texts
    ({"text_consent": "on"}, False),
    ({"SMS consent": "Yes"}, True),
    ({"smsConsent": "no"}, False),
    ({"smsConsent": ""}, False),
    ({"callConsent": "yes"}, False),  # a call answer alone never speaks for texts
    ({"Can we text or call you, do you agree?": "yes"}, False),  # only the agreed field name
])
def test_text_consent_is_its_own_answer(payload: dict[str, str], texts: bool) -> None:
    assert parsers.normalise(payload).text_consent is texts


def test_the_text_answer_is_not_a_call_answer_or_a_form_answer() -> None:
    lead = parsers.normalise({"smsConsent": "yes", "textConsent": "yes", "email": "a@example.com"})
    assert (lead.call_consent, lead.answers) == (False, {})


@pytest.mark.parametrize(("wording", "covers"), [
    ("You may call or text me about my enquiry. Reply STOP to opt out.", True),
    ("You may call me and send SMS about my enquiry; reply stop to opt out.", True),
    ("I agree to receive a call at the number above. I can say stop at any time.", False),
    ("You may call or text me about my enquiry.", False),  # no way out named
    ("You may call me in this context. Say stop any time.", False),
    ("", False),
    (None, False),
])
def test_which_saved_wording_covers_texts(wording: str | None, covers: bool) -> None:
    assert parsers.wording_covers_texts(wording) is covers
